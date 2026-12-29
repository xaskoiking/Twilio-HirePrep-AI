"""Server-side unit tests for Hiring Manager Multi-Associate Scheduler (P1-P6)."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import httpx
import pytest
from twilio.request_validator import RequestValidator

from app.config import Settings, get_settings
from app.interview.prompts import build_script
from app.main import app
from app.storage.backend import MemoryBackend
from app.storage.store import CONFIG_PATH, CallStore, get_store, keyed_hash
from app.telephony.dialer import get_dialer
from app.telephony.scheduler import CallScheduler, get_scheduler

PHONE_PREFIX = "+141555501"
HR_TEST_CODE = "JUDGE-DEMO-2027"


class _RecordingDialer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def place_call(self, to_e164: str, session_id: str) -> str:
        self.calls.append((to_e164, session_id))
        return f"CA_hr_{len(self.calls)}"


def _make_env(retry_interval: float = 0.02, max_wait: float = 0.5):
    now = [datetime(2027, 1, 10, 15, 0, tzinfo=timezone.utc)]
    backend = MemoryBackend()
    backend.docs[CONFIG_PATH] = {
        "outbound_enabled": True,
        "daily_call_cap": 20,
        "per_number_daily_cap": 3,
        "max_concurrent_calls": 3,
        "hr_access_code_hash": keyed_hash("hr-test-key", "hr_code", HR_TEST_CODE),
    }
    store = CallStore(backend, hash_key="hr-test-key", clock=lambda: now[0])
    dialer = _RecordingDialer()
    scheduler = CallScheduler(
        max_pending=5,
        retry_interval_seconds=retry_interval,
        max_wait_seconds=max_wait,
    )
    settings = Settings(
        gcp_project_id="test-project",
        gemini_api_key="test-gemini",
        gemini_live_model="gemini-live-1",
        twilio_account_sid="AC_test",
        twilio_auth_token="test-auth-token",
        twilio_phone_number="+15550000000",
        public_base_url="https://example.run.app",
        enable_outbound=True,
        allowed_regions=("US",),
    )
    return now, backend, store, dialer, scheduler, settings


def _hr_payload(idx: int = 1, **overrides):
    base = {
        "request_id": str(uuid4()),
        "access_code": HR_TEST_CODE,
        "organizer_name": "Acme Cloud Recruiting",
        "first_name": f"Jordan{idx}",
        "last_name": "Vance",
        "role": "Senior Data Scientist",
        "round": "technical",
        "difficulty": "hard",
        "duration_seconds": 90,
        "topics": "BigQuery, Python",
        "resume_text": "Built BigQuery pipelines across 40 TB.",
        "phone": f"{PHONE_PREFIX}{idx:02d}",
        "delay_seconds": 0,
        "consent": True,
    }
    base.update(overrides)
    return base


# --- Test 1: Atomic Cancel vs Dial (P1) ---


@pytest.mark.asyncio
async def test_p1_cancel_and_claim_are_mutually_exclusive():
    _, backend, store, dialer, scheduler, _ = _make_env()
    res = await store.schedule_call(
        phone_e164="+14155550101",
        request_id=str(uuid4()),
        delay_seconds=60,
        details=await _sample_details(),
    )
    sid = res.session_id
    assert sid is not None
    assert f"resumes/{sid}" in backend.docs

    # Run claim and cancel concurrently: exactly one must win, never both!
    claim_outcome, cancel_ok = await asyncio.gather(
        store.claim_scheduled(sid),
        store.cancel_scheduled(sid),
    )
    assert (claim_outcome == "claimed") != cancel_ok
    if cancel_ok:
        assert backend.docs[f"sessions/{sid}"]["status"] == "canceled"
        assert f"resumes/{sid}" not in backend.docs
    else:
        assert backend.docs[f"sessions/{sid}"]["status"] == "reserved"
        # A subsequent cancel returns False (endpoint maps to 409)
        assert await store.cancel_scheduled(sid) is False


async def _sample_details():
    from app.storage.store import SessionDetails

    return SessionDetails(
        candidate_name="Jordan Vance",
        role="Senior Data Scientist",
        round="technical",
        difficulty="hard",
        resume_text="Built BigQuery pipelines.",
        session_type="screening",
        organizer_name="Acme Cloud Recruiting",
    )


# --- Test 2: Five associates at delay 0 with 3 lines (P2) ---


@pytest.mark.asyncio
async def test_p2_five_associates_queue_cleanly_behind_three_lines():
    _, _, store, dialer, scheduler, _ = _make_env(retry_interval=0.02, max_wait=1.0)
    sids: list[str] = []
    for i in range(1, 6):
        res = await store.schedule_call(
            phone_e164=f"+141555501{i:02d}",
            request_id=str(uuid4()),
            delay_seconds=0,
            details=await _sample_details(),
        )
        assert res.session_id is not None
        sids.append(res.session_id)
        scheduler.enqueue(
            session_id=res.session_id,
            phone_e164=f"+141555501{i:02d}",
            delay_seconds=0,
            store=store,
            dialer=dialer,
        )

    # Give first wave time to dial; max 3 concurrent lines may be active!
    await asyncio.sleep(0.08)
    assert len(dialer.calls) == 3

    # Release 2 slots -> the remaining 2 waiting associates dial automatically!
    for _, dialed_sid in list(dialer.calls[:2]):
        await store.release_slot(dialed_sid)

    await asyncio.sleep(0.10)
    assert len(dialer.calls) == 5
    await scheduler.shutdown()


# --- Test 3: Kill switch turned off while waiting (P1) ---


@pytest.mark.asyncio
async def test_p1_kill_switch_stops_waiting_scheduled_call():
    _, backend, store, dialer, scheduler, _ = _make_env()
    res = await store.schedule_call(
        phone_e164="+14155550111",
        request_id=str(uuid4()),
        delay_seconds=0,
        details=await _sample_details(),
    )
    sid = res.session_id
    assert sid is not None

    scheduler.enqueue(
        session_id=sid,
        phone_e164="+14155550111",
        delay_seconds=0.05,
        store=store,
        dialer=dialer,
    )
    # Disable outbound calling BEFORE the timer fires
    backend.docs[CONFIG_PATH]["outbound_enabled"] = False
    await asyncio.sleep(0.12)

    assert dialer.calls == []
    assert backend.docs[f"sessions/{sid}"]["status"] == "canceled"
    await scheduler.shutdown()


# --- Test 4: Lost timer shows expired after 10 min (P3) ---


@pytest.mark.asyncio
async def test_p3_lost_timer_computes_expired_on_read():
    now, _, store, _, _, _ = _make_env()
    res = await store.schedule_call(
        phone_e164="+14155550122",
        request_id=str(uuid4()),
        delay_seconds=60,
        details=await _sample_details(),
    )
    sid = res.session_id
    assert sid is not None

    # Before 10m grace -> still scheduled
    pub = await store.get_session_public(sid)
    assert pub is not None and pub["status"] == "scheduled"

    # Advance clock 14 minutes past scheduled_for (> 12m grace) -> expired on read AND claim refuses (R2)!
    now[0] = now[0] + timedelta(minutes=14)
    pub_after = await store.get_session_public(sid)
    assert pub_after is not None and pub_after["status"] == "expired"
    assert await store.claim_scheduled(sid) == "not_scheduled"


# --- Tests 5, 6 & 7: Duplicate request_id, Zero phone in storage/logs, Screening disclosure ---


@pytest.mark.asyncio
async def test_p4_p6_hr_endpoints_idempotency_privacy_and_screening_disclosure(capsys):
    _, backend, store, dialer, scheduler, settings = _make_env()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_dialer] = lambda: dialer
    app.dependency_overrides[get_scheduler] = lambda: scheduler
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            payload = _hr_payload(idx=7, delay_seconds=60)
            phone_digits = "4155550107"

            # 5: Same request_id sent twice -> one timer and one daily count
            r1 = await client.post("/hr/schedule-call", json=payload)
            assert r1.status_code == 200
            assert r1.headers["cache-control"] == "no-store"
            sid = r1.json()["session_id"]
            assert scheduler.pending_count == 1

            r2 = await client.post("/hr/schedule-call", json=payload)
            assert r2.status_code == 200
            assert r2.json()["session_id"] == sid
            assert scheduler.pending_count == 1
            assert backend.docs["counters/20270110-total"]["count"] == 1

            # 6: No phone number in ANY stored Firestore doc or log line!
            dumped_docs = json.dumps(backend.docs, default=str)
            assert phone_digits not in dumped_docs
            assert phone_digits not in capsys.readouterr().out

            # Cancel requires X-HR-Access-Code header: missing -> 403, valid -> 200, second -> 409
            assert (await client.post(f"/hr/cancel-scheduled/{sid}")).status_code == 403
            c1 = await client.post(
                f"/hr/cancel-scheduled/{sid}", headers={"X-HR-Access-Code": HR_TEST_CODE}
            )
            assert c1.status_code == 200 and c1.json() == {"canceled": True}
            c2 = await client.post(
                f"/hr/cancel-scheduled/{sid}", headers={"X-HR-Access-Code": HR_TEST_CODE}
            )
            assert c2.status_code == 409

            # Wrong access code -> 403 five times, then 6th attempt -> 429 lockout!
            for _ in range(5):
                bad = await client.post(
                    "/hr/schedule-call", json=_hr_payload(idx=12, access_code="WRONG-CODE")
                )
                assert bad.status_code == 403
            locked = await client.post(
                "/hr/schedule-call", json=_hr_payload(idx=13, access_code=HR_TEST_CODE)
            )
            assert locked.status_code == 429

            # 7: Screening disclosure (R1: no role spoken, unverified wording) vs Practice disclosure
            details = await _sample_details()
            res_scr = await store.reserve_call(
                visitor="1.2.3.4",
                phone_e164="+14155550108",
                request_id=str(uuid4()),
                details=details,
            )
            scr_sid = res_scr.session_id
            assert scr_sid is not None
            form = {"CallSid": "CA_scr_1"}
            url = f"https://example.run.app/outbound-answer?session_id={scr_sid}"
            sig = RequestValidator("test-auth-token").compute_signature(url, form)
            twiml_scr = await client.post(
                f"/outbound-answer?session_id={scr_sid}",
                data=form,
                headers={"X-Twilio-Signature": sig},
            )
            assert twiml_scr.status_code == 200
            assert "gave the name Acme Cloud Recruiting" in twiml_scr.text
            assert "Senior Data Scientist" not in twiml_scr.text
            assert "practice coach" not in twiml_scr.text

            # R5: Screening opening does not interpolate raw role outside untrusted block
            script = build_script(details)
            assert "Acme Cloud Recruiting" in script.system_prompt
            assert "Senior Data Scientist" not in script.opening
            assert "shared with the hiring team" in script.wrap_up

            # R1 & S1: Organizer name with >3 digits, periods, or >5 words is rejected with 422
            bad_org = _hr_payload(idx=9, organizer_name="Call 8005550199 now")
            assert (await client.post("/hr/schedule-call", json=bad_org)).status_code == 422
            scam_org = _hr_payload(
                idx=10, organizer_name="IRS. You owe money. Press 1 or face arrest"
            )
            assert (await client.post("/hr/schedule-call", json=scam_org)).status_code == 422
            long_words_org = _hr_payload(idx=11, organizer_name="One Two Three Four Five Six")
            assert (await client.post("/hr/schedule-call", json=long_words_org)).status_code == 422

            # S2: NEUTRAL_FALLBACK_SCRIPT mentions neither "practice" nor "hiring team"
            from app.interview.prompts import NEUTRAL_FALLBACK_SCRIPT

            combined_fb = (
                NEUTRAL_FALLBACK_SCRIPT.system_prompt
                + " "
                + NEUTRAL_FALLBACK_SCRIPT.opening
                + " "
                + NEUTRAL_FALLBACK_SCRIPT.wrap_up
            ).lower()
            assert "practice" not in combined_fb
            assert "hiring team" not in combined_fb
    finally:
        await scheduler.shutdown()
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_r3_r4_r6_duplicate_when_full_retry_on_error_and_safe_session_read():
    from unittest.mock import patch

    _, backend, store, dialer, scheduler, settings = _make_env(retry_interval=0.02, max_wait=0.5)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_dialer] = lambda: dialer
    app.dependency_overrides[get_scheduler] = lambda: scheduler
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # R3: Fill all 5 pending slots; resending the 5th request_id still returns 200 (not 503)!
            fifth_payload = None
            fifth_sid = None
            for i in range(1, 6):
                p = _hr_payload(idx=i + 20, delay_seconds=60)
                resp = await client.post("/hr/schedule-call", json=p)
                assert resp.status_code == 200
                fifth_payload = p
                fifth_sid = resp.json()["session_id"]
            assert scheduler.pending_count == 5
            # Brand new 6th request gets 503
            sixth = await client.post("/hr/schedule-call", json=_hr_payload(idx=30, delay_seconds=60))
            assert sixth.status_code == 503
            # Resending the 5th request_id returns its existing session_id (200)
            dup = await client.post("/hr/schedule-call", json=fifth_payload)
            assert dup.status_code == 200 and dup.json()["session_id"] == fifth_sid

            # R6: If get_session_public raises in /outbound-answer, hang up politely (no practice fallback)
            form = {"CallSid": "CA_err_1"}
            url = f"https://example.run.app/outbound-answer?session_id={fifth_sid}"
            sig = RequestValidator("test-auth-token").compute_signature(url, form)
            with patch.object(store, "get_session_public", side_effect=RuntimeError("Firestore down")):
                # Mark reserved first so update_session succeeds
                backend.docs[f"sessions/{fifth_sid}"]["status"] = "reserved"
                twiml = await client.post(
                    f"/outbound-answer?session_id={fifth_sid}",
                    data=form,
                    headers={"X-Twilio-Signature": sig},
                )
            assert twiml.status_code == 200
            assert "no longer available" in twiml.text
            assert "practice coach" not in twiml.text
    finally:
        await scheduler.shutdown()
        app.dependency_overrides.clear()

    # R4: Transient storage error during claim_scheduled retries and still places the call
    _, _, store2, dialer2, sched2, _ = _make_env(retry_interval=0.02, max_wait=0.5)
    res = await store2.schedule_call(
        phone_e164="+14155550199",
        request_id=str(uuid4()),
        delay_seconds=0,
        details=await _sample_details(),
    )
    sid2 = res.session_id
    assert sid2 is not None
    orig_claim = store2.claim_scheduled
    attempts = {"n": 0}

    async def _flaky_claim(s: str) -> str:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("transient Firestore error")
        return await orig_claim(s)

    with patch.object(store2, "claim_scheduled", side_effect=_flaky_claim):
        sched2.enqueue(
            session_id=sid2,
            phone_e164="+14155550199",
            delay_seconds=0,
            store=store2,
            dialer=dialer2,
        )
        await asyncio.sleep(0.08)
    assert attempts["n"] >= 2
    assert len(dialer2.calls) == 1
    await sched2.shutdown()
