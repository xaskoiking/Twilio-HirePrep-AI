import audioop
import math
import numpy as np

from app.voice.audio import AiAudioConverter, CallerAudioConverter, is_speech_mulaw


def _make_sine_pcm16(sample_rate: int, duration_sec: float = 0.2, freq_hz: float = 440.0) -> bytes:
    n = int(sample_rate * duration_sec)
    t = np.arange(n, dtype=np.float64) / sample_rate
    wave = (0.5 * 32767.0 * np.sin(2.0 * math.pi * freq_hz * t)).astype(np.int16)
    return wave.tobytes()


def test_caller_audio_8k_mulaw_to_16k_pcm() -> None:
    conv = CallerAudioConverter()
    pcm_8k = _make_sine_pcm16(8000, duration_sec=0.2)
    mulaw_8k = audioop.lin2ulaw(pcm_8k, 2)

    out_chunks = []
    for i in range(0, len(mulaw_8k), 160):
        out_chunks.append(conv.convert(mulaw_8k[i : i + 160]))
    out_chunks.append(conv.flush())
    pcm_16k = b"".join(out_chunks)

    assert len(pcm_16k) % 2 == 0
    assert 5800 <= len(pcm_16k) <= 6800
    assert np.max(np.abs(np.frombuffer(pcm_16k, dtype=np.int16))) > 5000


def test_ai_audio_24k_pcm_to_8k_mulaw() -> None:
    conv = AiAudioConverter()
    pcm_24k = _make_sine_pcm16(24000, duration_sec=0.2)

    out_chunks = []
    for i in range(0, len(pcm_24k), 1920):
        out_chunks.append(conv.convert(pcm_24k[i : i + 1920]))
    out_chunks.append(conv.flush_and_reset())
    mulaw_8k = b"".join(out_chunks)

    assert 1450 <= len(mulaw_8k) <= 1700
    decoded_pcm = audioop.ulaw2lin(mulaw_8k, 2)
    assert np.max(np.abs(np.frombuffer(decoded_pcm, dtype=np.int16))) > 5000


def test_m4_no_audio_leaks_after_reset() -> None:
    """M4: After loud speech + reset(), a following turn of pure silence has zero loud burst."""
    conv = AiAudioConverter()
    loud_pcm = _make_sine_pcm16(24000, duration_sec=0.1, freq_hz=800.0)
    _ = conv.convert(loud_pcm)

    # Simulate interruption reset
    conv.reset()

    silence_pcm = b"\x00\x00" * 2400  # 100ms of pure silence at 24kHz
    mulaw_silence = conv.convert(silence_pcm) + conv.flush_and_reset()
    decoded = np.frombuffer(audioop.ulaw2lin(mulaw_silence, 2), dtype=np.int16)
    # Only mu-law quantization floor / soxr 1-LSB dither (<=16 out of 32767), zero burst from prior turn
    assert int(np.max(np.abs(decoded))) <= 16


def test_m1_speech_detection_distinguishes_speech_from_silence() -> None:
    silence_mulaw = audioop.lin2ulaw(b"\x00\x00" * 160, 2)
    speech_mulaw = audioop.lin2ulaw(_make_sine_pcm16(8000, duration_sec=0.02), 2)
    assert is_speech_mulaw(silence_mulaw) is False
    assert is_speech_mulaw(speech_mulaw) is True
    assert is_speech_mulaw(b"") is False


def test_empty_and_odd_length_chunks_safe() -> None:
    caller = CallerAudioConverter()
    ai = AiAudioConverter()
    assert caller.convert(b"") == b""
    assert ai.convert(b"") == b""
    assert ai.convert(b"\x01") == b""
