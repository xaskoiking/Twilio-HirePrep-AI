"""Unit tests for Milestone 3 & Round 18 fixes (H1-H11, G2, G3, G5, G6)."""

import asyncio
import audioop
import io
import wave
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from app.config import Settings, get_settings
from app.interview.evaluator import evaluate_interview, sanitize_report
from app.main import app
from app.storage.backend import MemoryBackend
from app.storage.store import CONFIG_PATH, CallStore, SessionDetails, get_store
from app.telephony.dialer import get_dialer
from app.voice.recorder import RECORDING_SAMPLE_RATE, StereoCallRecorder


class _FakeDialer:
    async def place_call(self, to_e164: str, session_id: str) -> str:
        return "CA_m3_test_sid"


@pytest.fixture()
def m3_client():
    backend = MemoryBackend()
    backend.docs[CONFIG_PATH] = {
        "outbound_enabled": True,
        "daily_call_cap": 20,
        "per_number_daily_cap": 3,
        "max_concurrent_calls": 3,
    }
    store = CallStore(backend, hash_key="test-hash-key")
    settings = Settings(
        gcp_project_id="test-project",
        gemini_api_key="test-gemini",
        gemini_live_model="gemini-live-1",
        twilio_account_sid="AC_test",
        twilio_auth_token="test-auth-token",
        twilio_phone_number="+15550000000",
        public_base_url="https://example.run.app",
        enable_outbound=True,
        gcs_recordings_bucket="test-private-bucket",
        allowed_regions=("US",),
    )
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_dialer] = lambda: _FakeDialer()
    try:
        yield TestClient(app), store
    finally:
        app.dependency_overrides.clear()


def _create_session(client: TestClient) -> str:
    resp = client.post(
        "/outbound-call",
        json={
            "request_id": str(uuid4()),
            "candidate_name": "Raghavan",
            "role": "Senior Data Scientist",
            "round": "technical",
            "difficulty": "tough",
            "topics": "BigQuery",
            "resume_text": "Built BigQuery pipelines.",
            "phone": "+1 415 555 2671",
            "consent": True,
        },
    )
    assert resp.status_code == 200
    return resp.json()["session_id"]


def _valid_raw_report(**overrides):
    base = {
        "overall_score": 82,
        "verdict": "Developing — Practice Recommended",
        "summary": "Clear fundamentals, but missed scale trade-offs.",
        "metrics": {
            "technical_depth": 80,
            "concrete_evidence": 75,
            "clarity_conciseness": 88,
            "followup_resilience": 84,
        },
        "authenticity_signal": {
            "level": "High",
            "explanation": "Handled unexpected follow-ups with concrete personal examples.",
        },
        "moments": [
            {
                "title": "BigQuery Join Skew",
                "start_time": "00:15",
                "end_time": "00:45",
                "strength": "Named pre-aggregation.",
                "gap": "Missed broadcast join trade-off.",
                "coaching_tip": "Quote row counts and latency.",
            },
            {
                "title": "Invalid Clip Should Be Dropped",
                "start_time": "99:99",
                "end_time": "01:20",
                "strength": "x",
                "gap": "y",
                "coaching_tip": "z",
            },
        ],
        "weakest_question": {
            "question": "How do you handle real-time streaming latency?",
            "start_time": "00:50",
            "end_time": "01:15",
            "why_weak": "Suggested batch processing for a real-time need.",
        },
        "hiring_manager_notes": ["Solid SQL partitioning knowledge.", "Probe Pub/Sub streaming."],
    }
    base.update(overrides)
    return base


# --- H3: Two clock-synced mono WAVs ---


def test_h3_mono_wav_pair_separates_caller_and_ai():
    rec = StereoCallRecorder()
    n = int(RECORDING_SAMPLE_RATE * 0.1)
    t = np.arange(n, dtype=np.float32) / RECORDING_SAMPLE_RATE
    caller_mulaw = audioop.lin2ulaw((12000 * np.sin(2 * np.pi * 440 * t)).astype(np.int16).tobytes(), 2)
    ai_mulaw = audioop.lin2ulaw((12000 * np.sin(2 * np.pi * 880 * t)).astype(np.int16).tobytes(), 2)

    rec.add_caller_mulaw(0, caller_mulaw)
    rec.buffer_ai_mulaw("m1", ai_mulaw)
    rec.commit_ai_mark("m1", played_at_stream_ms=300)

    caller_wav, ai_wav = rec.to_mono_wav_pair()
    with wave.open(io.BytesIO(caller_wav), "rb") as wf_c, wave.open(io.BytesIO(ai_wav), "rb") as wf_a:
        assert wf_c.getnchannels() == 1 and wf_a.getnchannels() == 1
        assert wf_c.getnframes() == wf_a.getnframes()
        c_pcm = np.frombuffer(wf_c.readframes(wf_c.getnframes()), dtype=np.int16)
        a_pcm = np.frombuffer(wf_a.readframes(wf_a.getnframes()), dtype=np.int16)

    assert np.max(np.abs(c_pcm[:800])) > 1000
    assert np.max(np.abs(a_pcm[:800])) == 0
    assert np.max(np.abs(a_pcm[1600:2400])) > 1000
    assert np.max(np.abs(c_pcm[1600:2400])) == 0


# --- H4 & H8: Strict report validation & MM:SS timestamps ---


def test_h4_h8_sanitize_report_rejects_empty_and_drops_bad_clips():
    # H4: Empty or incomplete Gemini JSON must return None (never made-up 50/100!)
    assert sanitize_report({}, duration_sec=120.0) is None
    assert sanitize_report({"overall_score": 80}, duration_sec=120.0) is None
    bad_metric = _valid_raw_report()
    bad_metric["metrics"]["followup_resilience"] = "bad"
    assert sanitize_report(bad_metric, duration_sec=120.0) is None
    bad_auth = _valid_raw_report()
    bad_auth["authenticity_signal"]["level"] = "Invalid"
    assert sanitize_report(bad_auth, duration_sec=120.0) is None

    # Valid report clamps out-of-range scores, parses MM:SS, and drops invalid clips (H8)
    raw = _valid_raw_report(overall_score=145)
    clean = sanitize_report(raw, duration_sec=120.0)
    assert clean is not None
    assert clean["overall_score"] == 100
    assert len(clean["moments"]) == 1
    assert clean["moments"][0]["start_sec"] == 15
    assert clean["moments"][0]["end_sec"] == 45
    assert clean["weakest_question"]["start_sec"] == 50
    assert clean["weakest_question"]["end_sec"] == 75


@pytest.mark.asyncio
async def test_h4_evaluate_interview_retries_once_on_bad_json():
    details = SessionDetails(
        candidate_name="Raghavan",
        role="Senior Data Scientist",
        round="technical",
        difficulty="tough",
    )
    calls = {"n": 0}

    def _flaky_gemini(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return {}  # First attempt incomplete -> retry once
        return _valid_raw_report(overall_score=87)

    with patch("app.interview.evaluator._call_gemini_eval_sync", side_effect=_flaky_gemini):
        report = await evaluate_interview(
            api_key="test-key",
            model="gemini-3.8-flash",
            caller_wav=b"RIFF" + b"\x00" * 50,
            ai_wav=b"RIFF" + b"\x00" * 50,
            duration_sec=120.0,
            details=details,
            call_sid="CA_retry_ok",
        )
    assert calls["n"] == 2
    assert report is not None and report["overall_score"] == 87


# --- H10: Cache-Control: no-store & private fields hidden ---


def test_h10_session_report_and_status_no_store_and_no_private_fields(m3_client):
    client, store = m3_client
    session_id = _create_session(client)
    sample_report = sanitize_report(_valid_raw_report(overall_score=78), 120.0)

    asyncio.run(
        store.update_session(
            session_id,
            status="completed",
            recording_blob="recordings/secret_blob_name.wav",
            duration_sec=120.0,
            report_status="ready",
            report=sample_report,
        )
    )

    st = client.get(f"/session-status/{session_id}")
    assert st.status_code == 200
    assert st.headers["cache-control"] == "no-store"
    assert st.json() == {
        "status": "completed",
        "report_status": "ready",
        "has_recording": True,
        "scheduled_for": None,
    }

    rep = client.get(f"/sessions/{session_id}/report")
    assert rep.status_code == 200
    assert rep.headers["cache-control"] == "no-store"
    body = rep.json()
    assert body["report"]["overall_score"] == 78
    assert "call_sid" not in body
    assert "recording_blob" not in body


# --- H2 & H7: True partial Range download & honest delete with retry ---


def test_h7_h2_partial_range_download_and_honest_delete(m3_client):
    client, store = m3_client
    session_id = _create_session(client)
    fake_wav = b"RIFF0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    asyncio.run(
        store.update_session(
            session_id,
            recording_blob="recordings/test_clip.wav",
            duration_sec=12.0,
        )
    )

    range_calls: list[tuple[int | None, int | None]] = []

    async def _fake_download_range(bucket: str, blob: str, start=None, end=None):
        range_calls.append((start, end))
        if start is not None and end is not None:
            return fake_wav[start : end + 1]
        return fake_wav

    with (
        patch("app.web.routes.get_recording_size", return_value=len(fake_wav)),
        patch("app.web.routes.download_recording_range", side_effect=_fake_download_range),
    ):
        partial = client.get(f"/sessions/{session_id}/audio", headers={"Range": "bytes=4-13"})
        assert partial.status_code == 206
        assert partial.content == fake_wav[4:14]
        assert partial.headers["content-range"] == f"bytes 4-13/{len(fake_wav)}"
        # H7: Verified only bytes 4..13 were requested from GCS!
        assert range_calls == [(4, 13)]

        bad_range = client.get(f"/sessions/{session_id}/audio", headers={"Range": "bytes=999-1000"})
        assert bad_range.status_code == 416

    # H2: When GCS delete fails -> 502, recording is hidden, AND blob is kept for retry!
    with patch("app.web.routes.delete_recording", return_value=False):
        fail_del = client.delete(f"/sessions/{session_id}/audio")
        assert fail_del.status_code == 502
    assert client.get(f"/sessions/{session_id}/audio").status_code == 404

    # H2: Retry succeeds once GCS delete works!
    deleted_blobs: list[str] = []

    async def _ok_delete(bucket: str, blob: str) -> bool:
        deleted_blobs.append(blob)
        return True

    with patch("app.web.routes.delete_recording", side_effect=_ok_delete):
        ok_del = client.delete(f"/sessions/{session_id}/audio")
        assert ok_del.status_code == 200
        assert ok_del.json() == {"deleted": True}
    assert deleted_blobs == ["recordings/test_clip.wav"]


# --- G3, I2, I3, I4, I5: Encrypted PDF, Raw Upload, Busy 503 & Live Kill Switch ---


def test_g3_i3_i4_i5_pdf_hardening(m3_client):
    from app.web import routes as web_routes

    client, store = m3_client
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("secret-password")
    buf = io.BytesIO()
    writer.write(buf)
    locked_pdf = buf.getvalue()

    # G3: Encrypted PDF returns 422 (never 500)
    resp = client.post(
        "/extract-resume",
        content=locked_pdf,
        headers={"Content-Type": "application/pdf"},
    )
    assert resp.status_code == 422
    assert "Could not read" in resp.json()["detail"]

    # I4: When PDF worker semaphore is busy, return 503 immediately
    with patch.object(web_routes._pdf_extract_lock, "locked", return_value=True):
        busy = client.post(
            "/extract-resume",
            content=locked_pdf,
            headers={"Content-Type": "application/pdf"},
        )
        assert busy.status_code == 503

    # I5: Live Firestore kill switch disables /extract-resume too (403)
    store._backend.docs[CONFIG_PATH]["outbound_enabled"] = False
    disabled = client.post(
        "/extract-resume",
        content=b"Senior Data Scientist",
        headers={"Content-Type": "text/plain"},
    )
    assert disabled.status_code == 403


# --- G6 & UI ---


def test_futuristic_ui_privacy_note_and_small_logo(m3_client):
    client, _ = m3_client
    page = client.get("/")
    assert page.status_code == 200
    for marker in (
        "/static/logo.jpg",
        "audio-deck",
        "delete-audio-btn",
        "report-root",
        "auth-level",
        "Google Gemini",
        "7 days",
    ):
        assert marker in page.text
    assert "default-src 'self'" in page.headers.get("content-security-policy", "")

    logo = client.get("/static/logo.jpg")
    assert logo.status_code == 200
    assert 1000 < len(logo.content) < 40_000


def test_90_second_quick_drill_option(m3_client):
    client, store = m3_client
    resp = client.post(
        "/outbound-call",
        json={
            "request_id": str(uuid4()),
            "candidate_name": "Raghavan",
            "role": "Data Scientist",
            "round": "technical",
            "difficulty": "tough",
            "duration_seconds": 90,
            "phone": "+1 415 555 2671",
            "consent": True,
        },
    )
    assert resp.status_code == 200
    sid = resp.json()["session_id"]
    details = asyncio.run(store.get_details(sid))
    assert details is not None and details.max_call_seconds == 90

    # Invalid duration (e.g. 600s) is rejected
    bad = client.post(
        "/outbound-call",
        json={
            "request_id": str(uuid4()),
            "role": "Data Scientist",
            "round": "technical",
            "difficulty": "tough",
            "duration_seconds": 600,
            "phone": "+1 415 555 2671",
            "consent": True,
        },
    )
    assert bad.status_code == 422


def test_verify_resume_precheck_and_website_ui_elements(m3_client):
    from app.web import routes as web_routes

    client, store = m3_client
    payload = {
        "role": "Senior Data Scientist",
        "resume_text": "Built BigQuery pipelines; thesis on Zero-Latency Quantum SQL Joins.",
    }

    fake_precheck = {
        "claims_to_probe": ["Cut BigQuery spend by 62% across 40 TB."],
        "verification_flags": ["Extraordinary technical claim: Zero-Latency Quantum SQL Joins."],
    }
    with patch("app.web.routes.verify_resume_claims", return_value=fake_precheck):
        resp = client.post("/verify-resume", json=payload)
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    assert resp.json()["verification_flags"] == fake_precheck["verification_flags"]

    # J4: Gemini failure returns 503 (never 200 with empty "clean" lists)
    with patch("app.web.routes.verify_resume_claims", return_value=None):
        fail_resp = client.post("/verify-resume", json=payload)
    assert fail_resp.status_code == 503

    # J3: Exceeding 2 concurrent scans returns 503 immediately
    old_active = web_routes._precheck_active
    try:
        web_routes._precheck_active = web_routes.MAX_CONCURRENT_PRECHECKS
        assert client.post("/verify-resume", json=payload).status_code == 503
    finally:
        web_routes._precheck_active = old_active

    # J3: Per-visitor hourly cap (5/hr) returns 429 on 6th request
    with patch("app.web.routes.verify_resume_claims", return_value=fake_precheck):
        for _ in range(3):  # 2 already used above (1 ok + 1 fail counted) -> total 5
            assert client.post("/verify-resume", json=payload).status_code == 200
        assert client.post("/verify-resume", json=payload).status_code == 429

    # Too short -> 422
    assert (
        client.post("/verify-resume", json={"role": "DS", "resume_text": "short"}).status_code
        == 422
    )

    # Kill switch off -> 403
    store._backend.docs[CONFIG_PATH]["outbound_enabled"] = False
    assert client.post("/verify-resume", json=payload).status_code == 403

    # Website UI includes confirm modal, PDF spinner, feature strip, pre-check & J1 CSS rule
    import re

    page = client.get("/")
    assert page.status_code == 200
    for marker in ("confirm-modal", "pdf-loader", "precheck-btn", "feature-strip", "analyzing-card"):
        assert marker in page.text
    # U1/U5/Round 31 UI guards: exactly 2 tabs, no inline styles, no duplicate IDs, no external http assets
    assert len(re.findall(r'role="tab"', page.text)) == 2
    assert 'style="' not in page.text
    ids = re.findall(r'\bid="([^"]+)"', page.text)
    assert len(ids) == len(set(ids)), f"Duplicate IDs: {[x for x in ids if ids.count(x) > 1]}"
    assert "http://" not in page.text and "https://" not in page.text

    css = client.get("/static/style.css")
    assert "[hidden] { display: none !important; }" in css.text
    assert "http://" not in css.text and "https://" not in css.text
    assert "data:" not in css.text


@pytest.mark.asyncio
async def test_silence_nudge_fires_once_when_caller_stays_silent():
    import json
    from app.voice.bridge import VoiceBridge
    from app.voice.gemini_live import GeminiEvent

    class _DummyWS:
        def __init__(self) -> None:
            self.bridge: VoiceBridge | None = None

        async def send_text(self, data: str) -> None:
            msg = json.loads(data)
            if msg.get("event") == "mark" and self.bridge is not None:
                self.bridge.timeline.record_mark_received(msg["mark"]["name"])

    class _DummyGemini:
        def __init__(self) -> None:
            self.sent_texts: list[str] = []
            self.events: asyncio.Queue[GeminiEvent | None] = asyncio.Queue()

        async def send_text(self, text: str) -> None:
            self.sent_texts.append(text)
            # L1/T8: Emit enough 24kHz PCM audio to produce a real chunk + mark + turn_complete.
            await self.events.put(GeminiEvent(kind="audio", audio_pcm_24k=b"\x10\x00" * 4800))
            await self.events.put(GeminiEvent(kind="turn_complete"))

        async def receive_events(self):
            while True:
                ev = await self.events.get()
                if ev is None:
                    return
                yield ev

    ws = _DummyWS()
    bridge = VoiceBridge(
        twilio_ws=ws,  # type: ignore[arg-type]
        token_store=None,  # type: ignore[arg-type]
        gemini_factory=lambda _: None,  # type: ignore[arg-type]
        silence_nudge_seconds=0.04,
    )
    ws.bridge = bridge
    gemini = _DummyGemini()
    bridge._gemini = gemini  # type: ignore[assignment]
    bridge.stream_sid = "MZ_test"
    bridge._ai_turn_idle.set()

    recv_task = asyncio.create_task(bridge._gemini_to_twilio())
    try:
        bridge._arm_silence_nudge()
        # Wait across 3+ nudge intervals: AI speaks check-in via _gemini_to_twilio,
        # but with no caller speech it must NOT repeat!
        await asyncio.sleep(0.18)
        assert len(gemini.sent_texts) == 1
        assert "silent" in gemini.sent_texts[0].lower()
    finally:
        bridge._cancel_silence_nudge()
        bridge._stop_event.set()
        await gemini.events.put(None)
        await recv_task
