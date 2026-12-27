import asyncio
import audioop
import base64
import json
import math
from typing import AsyncIterator

import numpy as np
import pytest

from app.storage.backend import MemoryBackend
from app.storage.store import CallStore
from app.voice.bridge import VoiceBridge
from app.voice.events import CallTimeline
from app.voice.gemini_live import GeminiEvent


def _speech_mulaw_b64() -> str:
    n = 160  # 20ms at 8kHz
    t = np.arange(n, dtype=np.float64) / 8000.0
    wave = (0.5 * 32767.0 * np.sin(2.0 * math.pi * 440.0 * t)).astype(np.int16)
    return base64.b64encode(audioop.lin2ulaw(wave.tobytes(), 2)).decode("ascii")


def _silence_mulaw_b64() -> str:
    return base64.b64encode(audioop.lin2ulaw(b"\x00\x00" * 160, 2)).decode("ascii")


class FakeTwilioWebSocket:
    def __init__(
        self,
        incoming_messages: list[dict],
        delayed_stop_sec: float | None = None,
        hang_forever: bool = False,
    ) -> None:
        self._incoming: asyncio.Queue[str] = asyncio.Queue()
        for msg in incoming_messages:
            self._incoming.put_nowait(json.dumps(msg))
        self._delayed_stop_sec = delayed_stop_sec
        self._hang_forever = hang_forever
        self.sent: list[dict] = []
        self.closed_code: int | None = None

    async def receive_text(self) -> str:
        if self._incoming.empty():
            if self._hang_forever:
                await asyncio.sleep(60)
            if self._delayed_stop_sec is not None:
                await asyncio.sleep(self._delayed_stop_sec)
                return json.dumps({"event": "stop"})
        return await self._incoming.get()

    async def send_text(self, data: str) -> None:
        self.sent.append(json.loads(data))

    async def close(self, code: int = 1000) -> None:
        self.closed_code = code


class FakeGeminiSession:
    def __init__(
        self,
        events: list[GeminiEvent],
        hang_on_connect: bool = False,
        disconnect_immediately: bool = False,
        event_delay: float = 0.01,
    ) -> None:
        self._events = events
        self._hang_on_connect = hang_on_connect
        self._disconnect_immediately = disconnect_immediately
        self._event_delay = event_delay
        self.connected = False
        self.closed = False
        self.received_audio: list[bytes] = []
        self.received_texts: list[str] = []

    async def connect(self) -> None:
        if self._hang_on_connect:
            await asyncio.sleep(60)
        self.connected = True

    async def send_audio(self, pcm_16k_bytes: bytes) -> None:
        self.received_audio.append(pcm_16k_bytes)

    async def send_text(self, text: str) -> None:
        self.received_texts.append(text)

    async def receive_events(self) -> AsyncIterator[GeminiEvent]:
        if self._disconnect_immediately:
            return
        for ev in self._events:
            await asyncio.sleep(self._event_delay)
            yield ev
        await asyncio.sleep(0.5)

    async def close(self) -> None:
        self.closed = True


def test_m1_m2_timeline_latency_with_silence_caller_turns_and_flushed_marks() -> None:
    """M1 & M2: Silent frames do not reset latency; caller turns recorded; flushed marks ignored."""
    now = [10.0]
    tl = CallTimeline(clock=lambda: now[0], speech_hangover_ms=300)

    # Caller speaks for 4 consecutive frames (80ms) from 100ms to 500ms
    tl.record_caller_audio(100, has_speech=True)
    tl.record_caller_audio(200, has_speech=True)
    tl.record_caller_audio(300, has_speech=True)
    now[0] = 10.4
    tl.record_caller_audio(500, has_speech=True)

    # 1500ms of silent frames follow (including a single 1-frame noise blip that must NOT reset timer!)
    for step in range(1, 16):
        now[0] = 10.4 + step * 0.1
        is_noise_blip = (step == 8)
        tl.record_caller_audio(500 + step * 100, has_speech=is_noise_blip)

    # Caller turn should have closed cleanly at last real speech (500ms)
    assert len(tl.caller_turns) == 1
    assert tl.caller_turns[0].end_stream_ms == 500

    # AI sends first audio chunk at t = 11.9 (1500ms after last real speech at 10.4)
    latency = tl.record_ai_audio_sent("m-1")
    assert latency == 1500
    assert tl.median_turn_latency_ms == 1500
    assert tl.max_turn_latency_ms == 1500

    # Generation finishes, but AI turn stays open until last played mark returns
    tl.record_ai_turn_complete()
    assert tl.is_ai_speaking is True
    tl.record_caller_audio(2400, has_speech=False)
    assert tl.record_mark_received("m-1") is True
    assert tl.is_ai_speaking is False
    assert tl.ai_turns[0].end_stream_ms == 2400

    # Barge-in flushes m-2; when Twilio echoes m-2 after clear, it is NOT counted as played
    tl.record_ai_audio_sent("m-2")
    assert tl.record_barge_in() == 1
    assert tl.record_mark_received("m-2") is False
    assert "m-2" not in tl.played_marks


@pytest.mark.asyncio
async def test_bridge_rejects_missing_invalid_and_reused_token() -> None:
    store = CallStore(MemoryBackend())
    gemini_created = False

    def factory(_prompt: str) -> FakeGeminiSession:
        nonlocal gemini_created
        gemini_created = True
        return FakeGeminiSession([])

    for payload in [
        {"event": "start", "start": {"streamSid": "MZ1", "callSid": "CA1", "customParameters": {}}},
        {
            "event": "start",
            "start": {
                "streamSid": "MZ1",
                "callSid": "CA1",
                "customParameters": {"stream_token": "bogus", "call_sid": "CA1"},
            },
        },
    ]:
        ws = FakeTwilioWebSocket([payload])
        await VoiceBridge(ws, store, factory).run()
        assert ws.closed_code == 1008
        assert gemini_created is False

    valid_token = await store.issue_stream_token("CA1")
    assert await store.consume_stream_token(valid_token, "CA1") is not None
    ws_reused = FakeTwilioWebSocket([
        {
            "event": "start",
            "start": {
                "streamSid": "MZ1",
                "callSid": "CA1",
                "customParameters": {"stream_token": valid_token, "call_sid": "CA1"},
            },
        }
    ])
    await VoiceBridge(ws_reused, store, factory).run()
    assert ws_reused.closed_code == 1008
    assert gemini_created is False


@pytest.mark.asyncio
async def test_m3_timeout_without_start_and_hanging_gemini_connect() -> None:
    store = CallStore(MemoryBackend())

    # Client never sends `start` -> closed after start_timeout_seconds
    ws_idle = FakeTwilioWebSocket([], hang_forever=True)
    bridge_idle = VoiceBridge(
        ws_idle, store, lambda _prompt: FakeGeminiSession([]), start_timeout_seconds=0.05
    )
    await asyncio.wait_for(bridge_idle.run(), timeout=1.0)
    assert ws_idle.closed_code == 1008

    # Gemini hangs on connect -> closed after gemini_connect_timeout_seconds
    token = await store.issue_stream_token("CA_HANG")
    ws_hang = FakeTwilioWebSocket(
        [
            {
                "event": "start",
                "start": {
                    "streamSid": "MZ_H",
                    "callSid": "CA_HANG",
                    "customParameters": {"stream_token": token, "call_sid": "CA_HANG"},
                },
            }
        ],
        hang_forever=True,
    )
    hanging_gemini = FakeGeminiSession([], hang_on_connect=True)
    bridge_hang = VoiceBridge(
        ws_hang,
        store,
        lambda _prompt: hanging_gemini,
        gemini_connect_timeout_seconds=0.05,
        max_call_seconds=1.0,
    )
    await asyncio.wait_for(bridge_hang.run(), timeout=1.0)
    assert ws_hang.closed_code == 1000
    assert hanging_gemini.closed is True


@pytest.mark.asyncio
async def test_bridge_audio_barge_in_caller_turns_and_clean_shutdown() -> None:
    store = CallStore(MemoryBackend())
    token = await store.issue_stream_token("CA_LIVE")

    speech_b64 = _speech_mulaw_b64()
    silence_b64 = _silence_mulaw_b64()
    ai_pcm_chunk = b"\x00\x10" * 2400

    fake_gemini = FakeGeminiSession([
        GeminiEvent(kind="audio", audio_pcm_24k=ai_pcm_chunk),
        GeminiEvent(kind="audio", audio_pcm_24k=ai_pcm_chunk),
        GeminiEvent(kind="interrupted"),
        GeminiEvent(kind="turn_complete"),
    ])

    incoming = [
        {"event": "connected"},
        {
            "event": "start",
            "start": {
                "streamSid": "MZ_LIVE",
                "callSid": "CA_LIVE",
                "customParameters": {"stream_token": token, "call_sid": "CA_LIVE"},
            },
        },
    ]
    for idx in range(5):
        incoming.append(
            {"event": "media", "media": {"timestamp": str((idx + 1) * 20), "payload": speech_b64}}
        )
    for idx in range(5, 10):
        incoming.append(
            {"event": "media", "media": {"timestamp": str((idx + 1) * 20), "payload": silence_b64}}
        )

    ws = FakeTwilioWebSocket(incoming, delayed_stop_sec=0.08)
    bridge = VoiceBridge(ws, store, lambda _prompt: fake_gemini, max_call_seconds=300, wrap_up_seconds=270)
    await bridge.run()

    assert fake_gemini.connected is True
    assert fake_gemini.closed is True
    assert ws.closed_code == 1000
    assert len(fake_gemini.received_audio) >= 1
    assert len(bridge.timeline.caller_turns) == 1

    sent_events = [m["event"] for m in ws.sent]
    assert "media" in sent_events
    assert "mark" in sent_events
    assert "clear" in sent_events
    assert bridge.timeline.barge_in_count == 1


@pytest.mark.asyncio
async def test_s1_wrap_up_and_hard_stop_short_timers() -> None:
    store = CallStore(MemoryBackend())
    token = await store.issue_stream_token("CA_TIMER")
    fake_gemini = FakeGeminiSession([], event_delay=0.01)

    ws = FakeTwilioWebSocket(
        [
            {
                "event": "start",
                "start": {
                    "streamSid": "MZ_T",
                    "callSid": "CA_TIMER",
                    "customParameters": {"stream_token": token, "call_sid": "CA_TIMER"},
                },
            }
        ],
        hang_forever=True,
    )

    bridge = VoiceBridge(
        ws,
        store,
        lambda _prompt: fake_gemini,
        wrap_up_seconds=0.05,
        max_call_seconds=0.12,
        wrap_up_wait_turn_seconds=0.02,
    )
    await asyncio.wait_for(bridge.run(), timeout=1.0)
    assert any("30 seconds left" in t for t in fake_gemini.received_texts)
    assert fake_gemini.closed is True
    assert ws.closed_code == 1000


@pytest.mark.asyncio
async def test_gemini_disconnect_mid_call_closes_cleanly() -> None:
    store = CallStore(MemoryBackend())
    token = await store.issue_stream_token("CA_DROP")
    fake_gemini = FakeGeminiSession([], disconnect_immediately=True)

    ws = FakeTwilioWebSocket(
        [
            {
                "event": "start",
                "start": {
                    "streamSid": "MZ_D",
                    "callSid": "CA_DROP",
                    "customParameters": {"stream_token": token, "call_sid": "CA_DROP"},
                },
            }
        ],
        hang_forever=True,
    )

    bridge = VoiceBridge(ws, store, lambda _prompt: fake_gemini, max_call_seconds=10.0, wrap_up_seconds=8.0)
    await asyncio.wait_for(bridge.run(), timeout=1.0)
    assert fake_gemini.closed is True
    assert ws.closed_code == 1000


class ReactiveWrapUpGemini:
    """Fake Gemini that reproduces both N1 cases: old turn interrupted, or empty turn before goodbye."""

    def __init__(self, case: str) -> None:
        self._case = case
        self._queue: asyncio.Queue[GeminiEvent] = asyncio.Queue()
        self.connected = False
        self.closed = False
        self.goodbye_audio_sent = False

    async def connect(self) -> None:
        self.connected = True
        if self._case == "old_turn_still_talking":
            # Start an active AI turn right away so AI is still speaking when wrap-up fires
            self._queue.put_nowait(GeminiEvent(kind="audio", audio_pcm_24k=b"\x00\x10" * 2400))

    async def send_audio(self, pcm_16k_bytes: bytes) -> None:
        pass

    async def send_text(self, text: str) -> None:
        if "30 seconds left" not in text:
            return
        if self._case == "old_turn_still_talking":
            # Old turn gets interrupted + finishes before goodbye starts
            await self._queue.put(GeminiEvent(kind="interrupted"))
            await self._queue.put(GeminiEvent(kind="turn_complete"))
        elif self._case == "preparing_reply_no_audio":
            # Prior turn finishes with no audio after wrap-up starts
            await self._queue.put(GeminiEvent(kind="turn_complete"))
        elif self._case == "trailing_old_chunk_then_interrupted":
            # O1: One last chunk of the old answer arrives after wrap-up, then gets interrupted
            await self._queue.put(GeminiEvent(kind="audio", audio_pcm_24k=b"\x00\x10" * 2400))
            await self._queue.put(GeminiEvent(kind="interrupted"))
            await self._queue.put(GeminiEvent(kind="turn_complete"))

        # Now emit the real goodbye audio turn
        await asyncio.sleep(0.02)
        self.goodbye_audio_sent = True
        await self._queue.put(GeminiEvent(kind="audio", audio_pcm_24k=b"\x00\x10" * 2400))
        await self._queue.put(GeminiEvent(kind="turn_complete"))

    async def receive_events(self) -> AsyncIterator[GeminiEvent]:
        while True:
            ev = await self._queue.get()
            yield ev

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    ["old_turn_still_talking", "preparing_reply_no_audio", "trailing_old_chunk_then_interrupted"],
)
async def test_n1_wrap_up_waits_for_real_goodbye_turn(case: str) -> None:
    """N1: Call must not end on an interrupted/empty old turn before the real goodbye plays."""
    store = CallStore(MemoryBackend())
    token = await store.issue_stream_token(f"CA_N1_{case}")
    fake_gemini = ReactiveWrapUpGemini(case)

    class AutoMarkTwilioWS(FakeTwilioWebSocket):
        async def send_text(self, data: str) -> None:
            await super().send_text(data)
            msg = json.loads(data)
            if msg.get("event") == "mark":
                mark_name = msg["mark"]["name"]
                # Echo mark back after brief playback delay
                async def _ack() -> None:
                    await asyncio.sleep(0.01)
                    await self._incoming.put(json.dumps({"event": "mark", "mark": {"name": mark_name}}))
                asyncio.create_task(_ack())

    ws = AutoMarkTwilioWS(
        [
            {
                "event": "start",
                "start": {
                    "streamSid": "MZ_N1",
                    "callSid": f"CA_N1_{case}",
                    "customParameters": {"stream_token": token, "call_sid": f"CA_N1_{case}"},
                },
            }
        ],
        hang_forever=False,
    )

    bridge = VoiceBridge(
        ws,
        store,
        lambda _prompt: fake_gemini,
        wrap_up_seconds=0.04,
        wrap_up_wait_turn_seconds=0.02,
        max_call_seconds=1.5,
    )
    await asyncio.wait_for(bridge.run(), timeout=1.2)
    assert fake_gemini.goodbye_audio_sent is True
    assert fake_gemini.closed is True
    assert ws.closed_code == 1000

