import pytest
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from app.config import Settings, get_settings
from app.main import app
from app.telephony.media_stream import ActiveCallLimiter
from app.telephony.security import StreamTokenStore, validate_twilio_signature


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


def test_stream_token_single_use_and_expiry() -> None:
    now = [100.0]
    store = StreamTokenStore(ttl_seconds=60, clock=lambda: now[0])

    tok = store.issue("CA123")
    assert store.consume(tok, "CA999") is False
    tok2 = store.issue("CA123")
    assert store.consume(tok2, "CA123") is True
    assert store.consume(tok2, "CA123") is False

    tok3 = store.issue("CA456")
    now[0] += 61.0
    assert store.consume(tok3, "CA456") is False
    assert store.consume(None, "CA456") is False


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
    client = TestClient(app)
    validator = RequestValidator(settings.twilio_auth_token)

    try:
        # S3: /health (not /healthz)
        assert client.get("/health").status_code == 200
        assert client.get("/healthz").status_code == 404

        # Outbound disabled in M1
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
