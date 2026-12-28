"""Unit tests for Milestone 2 Part 2: Stereo WAV recording, PDF/TXT resume upload, candidate_name, and UI."""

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
from twilio.request_validator import RequestValidator

from app.config import Settings, get_settings
from app.interview.prompts import build_script
from app.main import app
from app.storage.backend import MemoryBackend
from app.storage.store import CONFIG_PATH, CallStore, get_store
from app.telephony.dialer import get_dialer
from app.voice.recorder import RECORDING_SAMPLE_RATE, StereoCallRecorder, upload_recording


def _tone_mulaw(freq_hz: float, duration_ms: int = 100, amplitude: int = 10000) -> bytes:
    n = int(RECORDING_SAMPLE_RATE * duration_ms / 1000)
    t = np.arange(n, dtype=np.float32) / RECORDING_SAMPLE_RATE
    pcm = (amplitude * np.sin(2 * np.pi * freq_hz * t)).astype(np.int16)
    return audioop.lin2ulaw(pcm.tobytes(), 2)


def _make_minimal_text_pdf(text: str) -> bytes:
    """Build a valid single-page PDF containing readable text without external deps."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        (
            f"5 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1")
            + stream
            + b"\nendstream endobj\n"
        ),
    ]
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = []
    for obj in objs:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.write(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    return buf.getvalue()


def _make_blank_pages_pdf(num_pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class _FakeDialer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def place_call(self, to_e164: str, session_id: str) -> str:
        self.calls.append((to_e164, session_id))
        return "CA_part2_test_sid"


@pytest.fixture()
def part2_client():
    backend = MemoryBackend()
    backend.docs[CONFIG_PATH] = {
        "outbound_enabled": True,
        "daily_call_cap": 20,
        "per_number_daily_cap": 3,
        "max_concurrent_calls": 3,
    }
    store = CallStore(backend, hash_key="test-hash-key")
    dialer = _FakeDialer()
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
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_dialer] = lambda: dialer
    try:
        yield TestClient(app), store, dialer
    finally:
        app.dependency_overrides.clear()


# --- Stereo WAV Recorder (B14) ---


def test_stereo_recorder_channels_and_barge_in_discard():
    rec = StereoCallRecorder()
    caller_chunk = _tone_mulaw(440.0, duration_ms=100)
    ai_played = _tone_mulaw(880.0, duration_ms=100)
    ai_flushed = _tone_mulaw(1320.0, duration_ms=100)

    # Caller speaks at t=0ms -> Left channel only
    rec.add_caller_mulaw(0, caller_chunk)
    # AI buffers two chunks; first plays (mark confirmed), second is flushed on barge-in
    rec.buffer_ai_mulaw("ai_1", ai_played)
    rec.buffer_ai_mulaw("ai_2", ai_flushed)
    assert rec.commit_ai_mark("ai_1", played_at_stream_ms=300) is True
    assert rec.discard_pending_ai() == 1
    assert rec.commit_ai_mark("ai_2", played_at_stream_ms=500) is False

    wav_bytes = rec.to_wav_bytes()
    assert wav_bytes
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == RECORDING_SAMPLE_RATE
        frames = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)

    left = frames[0::2]
    right = frames[1::2]
    # Caller energy in first 100ms (800 samples) on Left, silent on Right
    assert np.max(np.abs(left[:800])) > 1000
    assert np.max(np.abs(right[:800])) == 0
    # Played AI energy around 200-300ms (samples 1600:2400) on Right, silent on Left
    assert np.max(np.abs(right[1600:2400])) > 1000
    assert np.max(np.abs(left[1600:2400])) == 0
    # Total duration does not include the discarded 500ms chunk
    assert rec.duration_seconds <= 0.35


@pytest.mark.asyncio
async def test_upload_recording_success_and_failure_isolation():
    rec = StereoCallRecorder()
    rec.add_caller_mulaw(0, _tone_mulaw(440.0, duration_ms=50))

    # Empty bucket disables upload cleanly
    assert await upload_recording("", rec, call_sid="CA1") is None

    # Successful upload returns recordings/<hex>.wav
    uploaded: list[tuple[str, str, int]] = []

    def _fake_upload(bucket: str, blob: str, data: bytes) -> None:
        uploaded.append((bucket, blob, len(data)))

    with patch("app.voice.recorder._upload_sync", side_effect=_fake_upload):
        blob_name = await upload_recording("my-private-bucket", rec, call_sid="CA1")
    assert blob_name is not None
    assert blob_name.startswith("recordings/") and blob_name.endswith(".wav")
    assert len(uploaded) == 1 and uploaded[0][0] == "my-private-bucket"

    # Upload failure is swallowed and returns None (never crashes a call)
    with patch("app.voice.recorder._upload_sync", side_effect=RuntimeError("GCS down")):
        assert await upload_recording("my-private-bucket", rec, call_sid="CA1") is None


# --- Resume Upload (/extract-resume) ---


def test_extract_resume_txt_and_truncation(part2_client):
    client, _, _ = part2_client
    resp = client.post(
        "/extract-resume",
        content=b"Senior Data Scientist\nBigQuery, Python",
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["truncated"] is False
    assert "BigQuery" in body["text"]

    # Over 8,000 chars is truncated cleanly
    long_txt = ("A" * 9000).encode("utf-8")
    resp_long = client.post(
        "/extract-resume",
        content=long_txt,
        headers={"Content-Type": "text/plain"},
    )
    assert resp_long.status_code == 200
    assert resp_long.json()["truncated"] is True
    assert len(resp_long.json()["text"]) == 8000


def test_extract_resume_pdf_and_limits(part2_client):
    client, _, _ = part2_client

    # Valid 1-page PDF
    pdf_bytes = _make_minimal_text_pdf("Raghavan Senior Data Scientist BigQuery")
    resp = client.post(
        "/extract-resume",
        content=pdf_bytes,
        headers={"Content-Type": "application/pdf"},
    )
    assert resp.status_code == 200
    assert "BigQuery" in resp.json()["text"]
    assert resp.json()["truncated"] is False

    # Rejects > 5 pages
    six_page_pdf = _make_blank_pages_pdf(6)
    resp_pages = client.post(
        "/extract-resume",
        content=six_page_pdf,
        headers={"Content-Type": "application/pdf"},
    )
    assert resp_pages.status_code == 422
    assert "5 pages" in resp_pages.json()["detail"]

    # Rejects > 2 MB
    oversized = b"x" * (2 * 1024 * 1024 + 1)
    resp_big = client.post(
        "/extract-resume",
        content=oversized,
        headers={"Content-Type": "text/plain"},
    )
    assert resp_big.status_code == 413

    # Rejects binary / non-UTF-8 file (e.g. .docx zip with NUL/invalid bytes)
    resp_bad = client.post(
        "/extract-resume",
        content=b"PK\x03\x04\x00\xff\xfe",
        headers={"Content-Type": "application/octet-stream"},
    )
    assert resp_bad.status_code == 422


# --- Candidate Name, Disclosure & Upgraded UI ---


def test_candidate_name_in_session_and_prompt(part2_client):
    client, store, _ = part2_client
    payload = {
        "request_id": str(uuid4()),
        "candidate_name": "Raghavan",
        "role": "Senior Data Scientist",
        "round": "technical",
        "difficulty": "tough",
        "topics": "BigQuery",
        "resume_text": "Built voice AI pipeline.",
        "phone": "+1 415 555 2671",
        "consent": True,
    }
    resp = client.post("/outbound-call", json=payload)
    assert resp.status_code == 200
    session_id = resp.json()["session_id"]

    # Name stored on session and placed inside untrusted prompt block
    details = asyncio.run(store.get_details(session_id))
    assert details is not None
    assert details.candidate_name == "Raghavan"
    script = build_script(details)
    assert "Candidate name: Raghavan" in script.system_prompt
    assert "address them by their first name" in script.opening

    # Rejects > 60 chars
    payload["request_id"] = str(uuid4())
    payload["candidate_name"] = "R" * 61
    resp_long = client.post("/outbound-call", json=payload)
    assert resp_long.status_code == 422


def test_disclosure_is_recorded_and_ui_elements(part2_client):
    client, _, _ = part2_client

    # Inbound disclosure says "is recorded" (B14)
    form = {"CallSid": "CA_rec_check"}
    sig = RequestValidator("test-auth-token").compute_signature(
        "https://example.run.app/incoming-call", form
    )
    twiml = client.post("/incoming-call", data=form, headers={"X-Twilio-Signature": sig})
    assert twiml.status_code == 200
    assert "is recorded" in twiml.text
    assert "may be recorded" not in twiml.text

    # Upgraded UI includes name, upload, mic button, and strict CSP
    page = client.get("/")
    assert page.status_code == 200
    assert "candidate-name" in page.text
    assert "resume-file" in page.text
    assert "mic-button" in page.text
    assert "default-src 'self'" in page.headers.get("content-security-policy", "")
