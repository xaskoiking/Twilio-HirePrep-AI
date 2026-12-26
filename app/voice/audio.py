"""Pure audio conversion and caller speech detection for Twilio <-> Gemini Live.

- Caller -> Gemini: 8 kHz mu-law -> 16-bit PCM -> 16 kHz 16-bit PCM
- Gemini -> Twilio: 24 kHz 16-bit PCM -> 8 kHz 16-bit PCM -> 8 kHz mu-law
"""

import audioop
import numpy as np
import soxr

TWILIO_SAMPLE_RATE = 8000
GEMINI_INPUT_SAMPLE_RATE = 16000
GEMINI_OUTPUT_SAMPLE_RATE = 24000

# Default RMS threshold (16-bit PCM scale 0..32767) to distinguish caller speech from line noise.
DEFAULT_SPEECH_RMS_THRESHOLD = 350


def is_speech_mulaw(mulaw_bytes: bytes, rms_threshold: int = DEFAULT_SPEECH_RMS_THRESHOLD) -> bool:
    """Return True if a mu-law frame has RMS energy above the speech threshold."""
    if not mulaw_bytes:
        return False
    pcm_8k = audioop.ulaw2lin(mulaw_bytes, 2)
    return audioop.rms(pcm_8k, 2) >= rms_threshold


class CallerAudioConverter:
    """Stateful 8 kHz mu-law -> 16 kHz 16-bit little-endian PCM converter."""

    def __init__(self) -> None:
        self._resampler = self._new_resampler()

    @staticmethod
    def _new_resampler() -> soxr.ResampleStream:
        return soxr.ResampleStream(
            in_rate=TWILIO_SAMPLE_RATE,
            out_rate=GEMINI_INPUT_SAMPLE_RATE,
            num_channels=1,
            dtype="int16",
            quality="HQ",
        )

    def reset(self) -> None:
        self._resampler = self._new_resampler()

    def convert(self, mulaw_bytes: bytes) -> bytes:
        if not mulaw_bytes:
            return b""
        pcm_8k = audioop.ulaw2lin(mulaw_bytes, 2)
        samples_8k = np.frombuffer(pcm_8k, dtype=np.int16)
        samples_16k = self._resampler.resample_chunk(samples_8k, last=False)
        if samples_16k.size == 0:
            return b""
        return samples_16k.astype(np.int16, copy=False).tobytes()

    def flush(self) -> bytes:
        samples_16k = self._resampler.resample_chunk(np.empty(0, dtype=np.int16), last=True)
        if samples_16k.size == 0:
            return b""
        return samples_16k.astype(np.int16, copy=False).tobytes()


class AiAudioConverter:
    """Stateful 24 kHz 16-bit little-endian PCM -> 8 kHz mu-law converter."""

    def __init__(self) -> None:
        self._resampler = self._new_resampler()

    @staticmethod
    def _new_resampler() -> soxr.ResampleStream:
        return soxr.ResampleStream(
            in_rate=GEMINI_OUTPUT_SAMPLE_RATE,
            out_rate=TWILIO_SAMPLE_RATE,
            num_channels=1,
            dtype="int16",
            quality="HQ",
        )

    def reset(self) -> None:
        """Discard any buffered audio (M4: call on barge-in or after flush on turn_complete)."""
        self._resampler = self._new_resampler()

    def convert(self, pcm_24k_bytes: bytes) -> bytes:
        if not pcm_24k_bytes:
            return b""
        usable_len = len(pcm_24k_bytes) - (len(pcm_24k_bytes) % 2)
        if usable_len == 0:
            return b""
        samples_24k = np.frombuffer(pcm_24k_bytes[:usable_len], dtype=np.int16)
        samples_8k = self._resampler.resample_chunk(samples_24k, last=False)
        if samples_8k.size == 0:
            return b""
        pcm_8k = samples_8k.astype(np.int16, copy=False).tobytes()
        return audioop.lin2ulaw(pcm_8k, 2)

    def flush_and_reset(self) -> bytes:
        """Flush trailing buffered samples at turn end and reset for the next turn (M4)."""
        samples_8k = self._resampler.resample_chunk(np.empty(0, dtype=np.int16), last=True)
        self.reset()
        if samples_8k.size == 0:
            return b""
        pcm_8k = samples_8k.astype(np.int16, copy=False).tobytes()
        return audioop.lin2ulaw(pcm_8k, 2)
