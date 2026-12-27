from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from app.config import Settings, get_settings
from app.main import app
from app.storage.backend import MemoryBackend
from app.storage.store import CallStore, get_store
from app.telephony.media_stream import ActiveCallLimiter
from app.telephony.security import validate_twilio_signature


def _test_settings() -> Settings:
    return Settings(
        gcp_project_id="",
        public_base_url="https://example.run.app",
        gemini_api_key="test-gemini-key",
        gemini_live_model="gemini-live-1",
        twilio_account_sid="AC00000000000000000000000000000000",
        twilio_auth_token="super-secret-test-auth-token",
        twilio_phone_number="+15550001111",
        max_concurrent_calls=3,
        enable_outbound=False,
        enable_twilio_signature_check=True,
    )


@pytest.mark.asyncio
async def test_stream_token_single_use_and_expiry() -> None:
    now = [datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc)]
    store = CallStore(MemoryBackend(), token_ttl_seconds=60, clock=lambda: now[0])

    tok = await store.issue_stream_token("CA123")
    assert await store.consume_stream_token(tok, "CA999") is None
    assert await store.consume_stream_token(tok, "CA123") is None  # a wrong attempt burns it

    tok2 = await store.issue_stream_token("CA123", "session-1")
    grant = await store.consume_stream_token(tok2, "CA123")
    assert grant is not None and grant.session_id == "session-1"
    assert await store.consume_stream_token(tok2, "CA123") is None

    tok3 = await store.issue_stream_token("CA456")
    now[0] += timedelta(seconds=61)
    assert await store.consume_stream_token(tok3, "CA456") is None
    assert await store.consume_stream_token(None, "CA456") is None


def test_twilio_signature_validation() -> None:
    auth_token = "super-secret-test-auth-token"
    url = "https://example.run.app/incoming-call"
    params = {"CallSid": "CA123", "From": "+15551234567"}
    sig = RequestValidator(auth_token).compute_signature(url, params)

    assert validate_twilio_signature(url, params, sig, auth_token) is True
    assert validate_twilio_signature(url, params, sig, "wrong-token") is False
    assert validate_twilio_signature(url, {"CallSid": "CA999"}, sig, auth_token) is False


def test_s5_active_call_limiter() -> None:
    limiter = ActiveCallLimiter()
    assert limiter.try_acquire(2) is True
    assert limiter.try_acquire(2) is True
    assert limiter.try_acquire(2) is False
    limiter.release()
    assert limiter.try_acquire(2) is True
    limiter.release()
    limiter.release()
    assert limiter.active_count == 0


def test_s6_validate_required_settings_fails_fast() -> None:
    bad = Settings(
        gcp_project_id="",
        public_base_url="https://example.run.app",
        gemini_api_key="",
        gemini_live_model="gemini-live-1",
        twilio_account_sid="",
        twilio_auth_token="",
        twilio_phone_number="",
        enable_twilio_signature_check=True,
    )
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        bad.validate_required()


def test_routes_health_press_1_gather_goodbye_and_outbound_disabled() -> None:
    settings = _test_settings()
    app.dependency_overrides[get_settings] = lambda: settings
    store = CallStore(MemoryBackend())
    app.dependency_overrides[get_store] = lambda: store
    client = TestClient(app)
    validator = RequestValidator(settings.twilio_auth_token)

    try:
        # S3: /health (not /healthz)
        assert client.get("/health").status_code == 200
        assert client.get("/healthz").status_code == 404

        # Outbound is off unless ENABLE_OUTBOUND is set
        assert client.post("/outbound-call").status_code == 403

        # Incoming call rejects missing signature
        assert client.post("/incoming-call", data={"CallSid": "CA1"}).status_code == 403

        # Incoming call returns <Gather> Press-1 before <Stream>
        inc_params = {"CallSid": "CA1"}
        inc_sig = validator.compute_signature("https://example.run.app/incoming-call", inc_params)
        resp = client.post(
            "/incoming-call",
            data=inc_params,
            headers={"X-Twilio-Signature": inc_sig},
        )
        assert resp.status_code == 200
        assert "<Gather" in resp.text
        assert "<Stream" not in resp.text

        # Gather Digits=1 returns <Stream> + <Parameter name="stream_token"> + S2 closing <Say>
        g_params = {"CallSid": "CA1", "Digits": "1"}
        g_sig = validator.compute_signature("https://example.run.app/gather-confirm", g_params)
        resp_ok = client.post(
            "/gather-confirm",
            data=g_params,
            headers={"X-Twilio-Signature": g_sig},
        )
        assert resp_ok.status_code == 200
        assert 'url="wss://example.run.app/media-stream"' in resp_ok.text
        assert 'name="stream_token"' in resp_ok.text
        assert "?" not in resp_ok.text.split('url="')[1].split('"')[0]
        assert "Thanks for practicing. Goodbye." in resp_ok.text

        # Gather Digits=2 hangs up without opening stream
        g_no = {"CallSid": "CA2", "Digits": "2"}
        g_no_sig = validator.compute_signature("https://example.run.app/gather-confirm", g_no)
        resp_no = client.post(
            "/gather-confirm",
            data=g_no,
            headers={"X-Twilio-Signature": g_no_sig},
        )
        assert resp_no.status_code == 200
        assert "<Hangup" in resp_no.text
        assert "<Stream" not in resp_no.text
    finally:
        app.dependency_overrides.clear()
