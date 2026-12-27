"""8 kHz 16-bit stereo WAV call recorder & private GCS uploader (B14).

- Left channel: Caller audio placed at Twilio `media.timestamp`.
- Right channel: AI audio placed only when its Twilio `mark` confirms playback
  (unplayed AI audio flushed by `clear` on barge-in is discarded).
- Recording failures are isolated so they never disrupt a live call.
"""

import asyncio
import audioop
import io
import secrets
import wave

import numpy as np

from app.logging_utils import log_event

RECORDING_SAMPLE_RATE = 8000
MAX_RECORDING_SECONDS = 360  # 6-minute hard cap (~11.5 MB stereo 16-bit WAV)
MAX_SAMPLES = RECORDING_SAMPLE_RATE * MAX_RECORDING_SECONDS


class StereoCallRecorder:
    """In-memory 8 kHz 16-bit stereo PCM mixer (Left=caller, Right=AI)."""

    def __init__(self, max_seconds: int = MAX_RECORDING_SECONDS) -> None:
        self._max_samples = RECORDING_SAMPLE_RATE * max_seconds
        self._left = np.zeros(RECORDING_SAMPLE_RATE * 10, dtype=np.int16)
        self._right = np.zeros(RECORDING_SAMPLE_RATE * 10, dtype=np.int16)
        self._length = 0
        self._pending_ai: dict[str, np.ndarray] = {}
        self._ai_cursor_sample = 0

    def _ensure_capacity(self, end_sample: int) -> None:
        capped = min(end_sample, self._max_samples)
        if capped <= self._left.size:
            return
        new_cap = min(self._max_samples, max(capped, self._left.size * 2))
        new_left = np.zeros(new_cap, dtype=np.int16)
        new_right = np.zeros(new_cap, dtype=np.int16)
        new_left[: self._left.size] = self._left
        new_right[: self._right.size] = self._right
        self._left = new_left
        self._right = new_right

    def add_caller_mulaw(self, stream_ms: int, mulaw_bytes: bytes) -> None:
        if not mulaw_bytes:
            return
        pcm = np.frombuffer(audioop.ulaw2lin(mulaw_bytes, 2), dtype=np.int16)
        start = max(0, int((stream_ms * RECORDING_SAMPLE_RATE) // 1000))
        if start >= self._max_samples:
            return
        end = min(start + pcm.size, self._max_samples)
        count = end - start
        if count <= 0:
            return
        self._ensure_capacity(end)
        self._left[start:end] = pcm[:count]
        if end > self._length:
            self._length = end

    def buffer_ai_mulaw(self, mark_name: str, mulaw_bytes: bytes) -> None:
        """Hold outgoing AI audio until Twilio confirms playback via `mark`."""
        if not mulaw_bytes or not mark_name:
            return
        pcm = np.frombuffer(audioop.ulaw2lin(mulaw_bytes, 2), dtype=np.int16)
        self._pending_ai[mark_name] = pcm.copy()

    def commit_ai_mark(self, mark_name: str, played_at_stream_ms: int) -> bool:
        """Place played AI audio on the Right channel aligned to when it finished playing."""
        pcm = self._pending_ai.pop(mark_name, None)
        if pcm is None or pcm.size == 0:
            return False
        end_hint = max(pcm.size, int((played_at_stream_ms * RECORDING_SAMPLE_RATE) // 1000))
        # Avoid overlapping earlier played AI chunks while keeping sync with stream clock.
        start = max(self._ai_cursor_sample, end_hint - pcm.size)
        if start >= self._max_samples:
            return False
        end = min(start + pcm.size, self._max_samples)
        count = end - start
        if count <= 0:
            return False
        self._ensure_capacity(end)
        self._right[start:end] = pcm[:count]
        self._ai_cursor_sample = end
        if end > self._length:
            self._length = end
        return True

    def discard_pending_ai(self) -> int:
        """Drop unplayed AI audio after Twilio `clear` (barge-in)."""
        dropped = len(self._pending_ai)
        self._pending_ai.clear()
        return dropped

    @property
    def duration_seconds(self) -> float:
        return round(self._length / RECORDING_SAMPLE_RATE, 2)

    def to_wav_bytes(self) -> bytes:
        if self._length == 0:
            return b""
        stereo = np.empty(self._length * 2, dtype=np.int16)
        stereo[0::2] = self._left[: self._length]
        stereo[1::2] = self._right[: self._length]

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(RECORDING_SAMPLE_RATE)
            wf.writeframes(stereo.tobytes())
        return buf.getvalue()


def _upload_sync(bucket_name: str, blob_name: str, wav_bytes: bytes) -> None:
    from google.cloud import storage

    client = storage.Client()
    bucket = client.bucket(bucket_name)
    blob = bucket.blob(blob_name)
    blob.upload_from_string(wav_bytes, content_type="audio/wav")


async def upload_recording(
    bucket_name: str,
    recorder: StereoCallRecorder,
    call_sid: str | None = None,
) -> str | None:
    """Upload stereo WAV to private GCS under a random ID; never raises."""
    if not bucket_name:
        return None
    try:
        wav_bytes = recorder.to_wav_bytes()
        if not wav_bytes:
            return None
        blob_name = f"recordings/{secrets.token_hex(16)}.wav"
        await asyncio.to_thread(_upload_sync, bucket_name, blob_name, wav_bytes)
        log_event(
            "recording_saved",
            call_id=call_sid,
            size_bytes=len(wav_bytes),
            duration_sec=recorder.duration_seconds,
        )
        return blob_name
    except Exception as exc:
        log_event(
            "recording_upload_failed",
            severity="WARNING",
            call_id=call_sid,
            error_type=type(exc).__name__,
        )
        return None
