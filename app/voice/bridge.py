"""Twilio Media Streams <-> Gemini Live real-time call bridge (M1–M4, S1).

Handles:
- Bounded timeout (5s) for Twilio `start` + single-use stream token authentication.
- Overall call timer started immediately after token acceptance + 10s Gemini connect timeout.
- Energy-based caller speech detection + stream-clock caller/AI turn timeline.
- Clean resampler reset on barge-in and flush-and-reset on turn_complete (M4).
- Non-interruptive wrap-up at 4:30 (waits up to 10s for current turn, ends once goodbye plays).
"""

import asyncio
import base64
import json
from typing import Any, Callable, Protocol

from app.logging_utils import log_event
from app.telephony.security import StreamTokenStore
from app.voice.audio import AiAudioConverter, CallerAudioConverter, is_speech_mulaw
from app.voice.events import CallTimeline
from app.voice.gemini_live import GeminiSessionProtocol


class TwilioWebSocketProtocol(Protocol):
    async def receive_text(self) -> str: ...
    async def send_text(self, data: str) -> None: ...
    async def close(self, code: int = 1000) -> None: ...


class VoiceBridge:
    def __init__(
        self,
        twilio_ws: TwilioWebSocketProtocol,
        token_store: StreamTokenStore,
        gemini_factory: Callable[[], GeminiSessionProtocol],
        max_call_seconds: float = 300.0,
        wrap_up_seconds: float = 270.0,
        start_timeout_seconds: float = 5.0,
        gemini_connect_timeout_seconds: float = 10.0,
        wrap_up_wait_turn_seconds: float = 10.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._twilio_ws = twilio_ws
        self._token_store = token_store
        self._gemini_factory = gemini_factory
        self._max_call_seconds = max_call_seconds
        self._wrap_up_seconds = wrap_up_seconds
        self._start_timeout_seconds = start_timeout_seconds
        self._gemini_connect_timeout_seconds = gemini_connect_timeout_seconds
        self._wrap_up_wait_turn_seconds = wrap_up_wait_turn_seconds

        self.call_sid: str | None = None
        self.stream_sid: str | None = None
        self.timeline = CallTimeline(clock=clock)

        self._caller_conv = CallerAudioConverter()
        self._ai_conv = AiAudioConverter()
        self._gemini: GeminiSessionProtocol | None = None
        self._mark_seq = 0
        self._closed = False
        self._stop_event = asyncio.Event()
        self._ai_turn_idle = asyncio.Event()
        self._ai_turn_idle.set()
        self._wrapping_up = False
        self._goodbye_turn_started = False
        self._goodbye_done = asyncio.Event()

    async def _authenticate_start(self) -> bool:
        """Wait up to start_timeout_seconds for Twilio `start` and validate stream_token (M3)."""
        async def _read_until_start() -> bool:
            while True:
                raw = await self._twilio_ws.receive_text()
                msg = json.loads(raw)
                event = msg.get("event")
                if event == "connected":
                    continue
                if event != "start":
                    log_event("ws_unexpected_initial_event", severity="WARNING", ws_event=str(event))
                    await self._twilio_ws.close(code=1008)
                    return False

                start_data = msg.get("start", {})
                custom = start_data.get("customParameters") or {}
                token = custom.get("stream_token")
                call_sid = start_data.get("callSid") or custom.get("call_sid")
                self.stream_sid = start_data.get("streamSid")
                self.call_sid = call_sid

                if not self._token_store.consume(token, call_sid):
                    log_event("ws_token_rejected", severity="WARNING", call_id=call_sid)
                    await self._twilio_ws.close(code=1008)
                    return False

                log_event("stream_started", call_id=self.call_sid)
                return True

        try:
            return await asyncio.wait_for(_read_until_start(), timeout=self._start_timeout_seconds)
        except asyncio.TimeoutError:
            log_event("ws_start_timeout", severity="WARNING")
            await self._twilio_ws.close(code=1008)
            return False

    async def run(self) -> None:
        if not await self._authenticate_start():
            return

        # M3: Start overall call timer immediately once token is accepted.
        timer_task = asyncio.create_task(self._call_timer(), name="call_timer")
        io_tasks: list[asyncio.Task[Any]] = []
        try:
            self._gemini = self._gemini_factory()
            try:
                await asyncio.wait_for(
                    self._gemini.connect(),
                    timeout=self._gemini_connect_timeout_seconds,
                )
            except asyncio.TimeoutError:
                log_event("gemini_connect_timeout", severity="ERROR", call_id=self.call_sid)
                self._stop_event.set()
                return

            if self._stop_event.is_set():
                return

            await self._gemini.send_text(
                "The caller has just connected. Greet them warmly in one short sentence and ask "
                "what role they are preparing for and one project or achievement they want to practice."
            )

            io_tasks = [
                asyncio.create_task(self._twilio_to_gemini(), name="twilio_to_gemini"),
                asyncio.create_task(self._gemini_to_twilio(), name="gemini_to_twilio"),
            ]
            all_tasks = [timer_task, *io_tasks]
            done, pending = await asyncio.wait(all_tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                exc = task.exception()
                if exc and not isinstance(exc, asyncio.CancelledError):
                    raise exc
        finally:
            if not timer_task.done():
                timer_task.cancel()
                await asyncio.gather(timer_task, return_exceptions=True)
            for task in io_tasks:
                if not task.done():
                    task.cancel()
            if io_tasks:
                await asyncio.gather(*io_tasks, return_exceptions=True)
            await self.close()

    async def _twilio_to_gemini(self) -> None:
        assert self._gemini is not None
        while not self._stop_event.is_set():
            raw = await self._twilio_ws.receive_text()
            msg = json.loads(raw)
            event = msg.get("event")

            if event == "media":
                media = msg.get("media", {})
                payload_b64 = media.get("payload", "")
                ts_ms = int(media.get("timestamp", "0") or 0)
                if payload_b64:
                    mulaw_bytes = base64.b64decode(payload_b64)
                    # M1 & M2: Detect real caller speech so silent frames don't reset latency timer
                    has_speech = is_speech_mulaw(mulaw_bytes)
                    self.timeline.record_caller_audio(ts_ms, has_speech=has_speech)
                    pcm_16k = self._caller_conv.convert(mulaw_bytes)
                    if pcm_16k:
                        await self._gemini.send_audio(pcm_16k)
            elif event == "mark":
                mark_name = (msg.get("mark") or {}).get("name", "")
                if mark_name:
                    self.timeline.record_mark_received(mark_name)
                    if not self.timeline.is_ai_speaking:
                        self._ai_turn_idle.set()
                        if self._wrapping_up and self._goodbye_turn_started:
                            self._goodbye_done.set()
            elif event == "stop":
                log_event("twilio_stream_stopped", call_id=self.call_sid)
                self._stop_event.set()
                return

    async def _gemini_to_twilio(self) -> None:
        assert self._gemini is not None
        async for ev in self._gemini.receive_events():
            if self._stop_event.is_set():
                return
            if ev.kind == "interrupted":
                # M4 & O1: Discard buffered AI audio on barge-in and clear goodbye flag if old turn was cut off
                self._ai_conv.reset()
                self._goodbye_turn_started = False
                flushed = self.timeline.record_barge_in()
                self._ai_turn_idle.set()
                await self._send_twilio_clear()
                log_event("barge_in", call_id=self.call_sid, flushed_marks=flushed)
            elif ev.kind == "audio" and ev.audio_pcm_24k:
                mulaw_out = self._ai_conv.convert(ev.audio_pcm_24k)
                if mulaw_out:
                    self._ai_turn_idle.clear()
                    if self._wrapping_up:
                        self._goodbye_turn_started = True
                    await self._send_twilio_audio(mulaw_out)
            elif ev.kind == "turn_complete":
                # M4: Flush trailing samples and reset resampler cleanly between turns
                tail_mulaw = self._ai_conv.flush_and_reset()
                if tail_mulaw:
                    if self._wrapping_up:
                        self._goodbye_turn_started = True
                    await self._send_twilio_audio(tail_mulaw)
                self.timeline.record_ai_turn_complete()
                if not self.timeline.is_ai_speaking:
                    self._ai_turn_idle.set()
                    if self._wrapping_up and self._goodbye_turn_started:
                        self._goodbye_done.set()

        # Gemini stream closed cleanly or unexpectedly
        log_event("gemini_stream_closed", call_id=self.call_sid)
        self._stop_event.set()

    async def _send_twilio_audio(self, mulaw_bytes: bytes) -> None:
        if not self.stream_sid:
            return
        self._mark_seq += 1
        mark_name = f"m-{self._mark_seq}"
        latency_ms = self.timeline.record_ai_audio_sent(mark_name)
        if latency_ms is not None:
            log_event(
                "turn_latency",
                call_id=self.call_sid,
                turn_index=len(self.timeline.turns),
                turn_latency_ms=latency_ms,
            )
        media_msg: dict[str, Any] = {
            "event": "media",
            "streamSid": self.stream_sid,
            "media": {"payload": base64.b64encode(mulaw_bytes).decode("ascii")},
        }
        mark_msg: dict[str, Any] = {
            "event": "mark",
            "streamSid": self.stream_sid,
            "mark": {"name": mark_name},
        }
        await self._twilio_ws.send_text(json.dumps(media_msg))
        await self._twilio_ws.send_text(json.dumps(mark_msg))

    async def _send_twilio_clear(self) -> None:
        if not self.stream_sid:
            return
        clear_msg = {"event": "clear", "streamSid": self.stream_sid}
        await self._twilio_ws.send_text(json.dumps(clear_msg))

    async def _call_timer(self) -> None:
        """Polite wrap-up at wrap_up_seconds (S1) and hard cap at max_call_seconds (M3)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._max_call_seconds

        if 0 < self._wrap_up_seconds < self._max_call_seconds:
            await asyncio.sleep(self._wrap_up_seconds)
            if self._stop_event.is_set():
                return

            # S1: Wait up to wrap_up_wait_turn_seconds for current AI turn to finish
            remaining_before_deadline = max(0.0, deadline - loop.time())
            wait_cap = min(self._wrap_up_wait_turn_seconds, remaining_before_deadline)
            if not self._ai_turn_idle.is_set() and wait_cap > 0:
                try:
                    await asyncio.wait_for(self._ai_turn_idle.wait(), timeout=wait_cap)
                except asyncio.TimeoutError:
                    pass

            if self._stop_event.is_set():
                return

            if self._gemini is not None:
                self._goodbye_turn_started = False
                self._wrapping_up = True
                self.timeline.skip_next_ai_latency()
                log_event("call_wrap_up_triggered", call_id=self.call_sid)
                await self._gemini.send_text(
                    "We have about 30 seconds left in this practice call. Please wrap up warmly "
                    "with one brief encouraging takeaway and say goodbye."
                )

            # End as soon as goodbye finishes playing, or at the hard deadline (S1)
            remaining = max(0.0, deadline - loop.time())
            if remaining > 0:
                try:
                    await asyncio.wait_for(self._goodbye_done.wait(), timeout=remaining)
                    log_event("call_wrap_up_completed", call_id=self.call_sid)
                    self._stop_event.set()
                    return
                except asyncio.TimeoutError:
                    pass
        else:
            await asyncio.sleep(self._max_call_seconds)

        if not self._stop_event.is_set():
            log_event("call_max_duration_reached", call_id=self.call_sid)
            self._stop_event.set()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop_event.set()
        self.timeline.finalize()

        if self._gemini is not None:
            try:
                await self._gemini.close()
            except Exception as exc:
                log_event(
                    "gemini_close_error",
                    severity="WARNING",
                    call_id=self.call_sid,
                    error_type=type(exc).__name__,
                )
            self._gemini = None

        try:
            await self._twilio_ws.close(code=1000)
        except Exception:
            pass

        log_event(
            "call_ended",
            call_id=self.call_sid,
            duration_sec=self.timeline.duration_seconds,
            caller_turns=len(self.timeline.caller_turns),
            ai_turns=len(self.timeline.ai_turns),
            barge_ins=self.timeline.barge_in_count,
            avg_turn_latency_ms=self.timeline.avg_turn_latency_ms,
            median_turn_latency_ms=self.timeline.median_turn_latency_ms,
            max_turn_latency_ms=self.timeline.max_turn_latency_ms,
        )
