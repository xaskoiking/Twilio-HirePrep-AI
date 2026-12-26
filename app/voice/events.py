"""Stream-clock turn timeline and latency metrics (M1, M2, A8, L1).

- Records caller turns (start_stream_ms, end_stream_ms) using speech detection + short hangover.
- Measures turn_latency_ms from caller finishing speaking (last speech frame) to first AI audio sent.
- Ends AI turns on the last *played* Twilio mark, ignoring marks flushed by `clear`.
"""

from dataclasses import dataclass
import time
from typing import Callable


@dataclass
class TurnRecord:
    turn_index: int
    speaker: str  # "caller" or "ai"
    start_stream_ms: int
    end_stream_ms: int | None = None
    interrupted: bool = False
    turn_latency_ms: int | None = None


class CallTimeline:
    def __init__(
        self,
        clock: Callable[[], float] | None = None,
        speech_hangover_ms: int = 300,
        min_speech_frames: int = 3,
    ) -> None:
        self._clock = clock or time.monotonic
        self._speech_hangover_ms = speech_hangover_ms
        self._min_speech_frames = min_speech_frames
        self.started_at = self._clock()
        self.latest_stream_ms: int = 0
        self.turns: list[TurnRecord] = []
        self.barge_in_count: int = 0

        self._pending_marks: list[str] = []
        self._flushed_marks: set[str] = set()
        self._played_marks: list[str] = []

        self._active_caller_turn: TurnRecord | None = None
        self._consecutive_speech_frames: int = 0
        self._caller_last_speech_stream_ms: int | None = None
        self._caller_last_speech_wall: float | None = None
        self._awaiting_first_ai_audio: bool = False
        self._skip_next_ai_latency: bool = False

        self._active_ai_turn: TurnRecord | None = None
        self._ai_generation_done: bool = False
        self._turn_counter: int = 0

    def _close_caller_turn(self) -> None:
        if self._active_caller_turn is not None:
            end_ms = (
                self._caller_last_speech_stream_ms
                if self._caller_last_speech_stream_ms is not None
                else self.latest_stream_ms
            )
            self._active_caller_turn.end_stream_ms = end_ms
            self._active_caller_turn = None

    def record_caller_audio(self, stream_ms: int, has_speech: bool) -> None:
        if stream_ms > self.latest_stream_ms:
            self.latest_stream_ms = stream_ms

        if has_speech:
            self._consecutive_speech_frames += 1
            # N4: Require min_speech_frames (3 frames = 60ms) in a row before treating as real speech
            if self._consecutive_speech_frames >= self._min_speech_frames:
                if self._active_caller_turn is None:
                    self._turn_counter += 1
                    self._active_caller_turn = TurnRecord(
                        turn_index=self._turn_counter,
                        speaker="caller",
                        start_stream_ms=stream_ms,
                    )
                    self.turns.append(self._active_caller_turn)
                self._caller_last_speech_stream_ms = stream_ms
                self._caller_last_speech_wall = self._clock()
                self._awaiting_first_ai_audio = True
        else:
            self._consecutive_speech_frames = 0
            # Close active caller turn once silence exceeds the hangover window (M1 & M2)
            if (
                self._active_caller_turn is not None
                and self._caller_last_speech_stream_ms is not None
                and (stream_ms - self._caller_last_speech_stream_ms) >= self._speech_hangover_ms
            ):
                self._close_caller_turn()

    def skip_next_ai_latency(self) -> None:
        """Exclude the next AI turn from latency stats (e.g., wrap-up or post-barge-in per N4)."""
        self._skip_next_ai_latency = True

    def record_ai_audio_sent(self, mark_name: str) -> int | None:
        """Record outgoing AI audio chunk; return turn_latency_ms on first chunk of the AI turn."""
        self._pending_marks.append(mark_name)
        latency_ms: int | None = None

        if self._active_ai_turn is None:
            # If caller turn was still open within hangover, close it at last speech timestamp
            self._close_caller_turn()
            self._turn_counter += 1
            self._ai_generation_done = False
            if self._skip_next_ai_latency:
                self._skip_next_ai_latency = False
                self._awaiting_first_ai_audio = False
            elif self._awaiting_first_ai_audio and self._caller_last_speech_wall is not None:
                latency_ms = max(0, int((self._clock() - self._caller_last_speech_wall) * 1000))
                self._awaiting_first_ai_audio = False
            self._active_ai_turn = TurnRecord(
                turn_index=self._turn_counter,
                speaker="ai",
                start_stream_ms=self.latest_stream_ms,
                turn_latency_ms=latency_ms,
            )
            self.turns.append(self._active_ai_turn)
        return latency_ms

    def record_barge_in(self) -> int:
        """Flush pending AI marks so post-clear echoes from Twilio aren't counted as played."""
        self.barge_in_count += 1
        self._skip_next_ai_latency = True
        flushed_count = len(self._pending_marks)
        self._flushed_marks.update(self._pending_marks)
        self._pending_marks.clear()
        if self._active_ai_turn is not None:
            self._active_ai_turn.end_stream_ms = self.latest_stream_ms
            self._active_ai_turn.interrupted = True
            self._active_ai_turn = None
        self._ai_generation_done = False
        return flushed_count

    def record_mark_received(self, mark_name: str) -> bool:
        """Return True only if mark corresponds to audio that actually finished playing (M2)."""
        if mark_name in self._flushed_marks:
            self._flushed_marks.discard(mark_name)
            return False
        if mark_name in self._pending_marks:
            self._pending_marks.remove(mark_name)
        self._played_marks.append(mark_name)

        # End AI turn once generation is complete and its final played mark returns
        if (
            self._active_ai_turn is not None
            and self._ai_generation_done
            and not self._pending_marks
        ):
            self._active_ai_turn.end_stream_ms = self.latest_stream_ms
            self._active_ai_turn = None
            self._ai_generation_done = False
        return True

    def record_ai_turn_complete(self) -> None:
        """Mark AI generation finished; close turn immediately only if no playback marks remain."""
        self._ai_generation_done = True
        if self._active_ai_turn is not None and not self._pending_marks:
            self._active_ai_turn.end_stream_ms = self.latest_stream_ms
            self._active_ai_turn = None
            self._ai_generation_done = False

    def finalize(self) -> None:
        """Close any open turns when the call terminates."""
        self._close_caller_turn()
        if self._active_ai_turn is not None:
            self._active_ai_turn.end_stream_ms = self.latest_stream_ms
            self._active_ai_turn = None

    @property
    def is_ai_speaking(self) -> bool:
        return self._active_ai_turn is not None

    @property
    def played_marks(self) -> list[str]:
        return list(self._played_marks)

    @property
    def caller_turns(self) -> list[TurnRecord]:
        return [t for t in self.turns if t.speaker == "caller"]

    @property
    def ai_turns(self) -> list[TurnRecord]:
        return [t for t in self.turns if t.speaker == "ai"]

    @property
    def avg_turn_latency_ms(self) -> int | None:
        latencies = [t.turn_latency_ms for t in self.ai_turns if t.turn_latency_ms is not None]
        if not latencies:
            return None
        return int(sum(latencies) / len(latencies))

    @property
    def median_turn_latency_ms(self) -> int | None:
        latencies = sorted(
            t.turn_latency_ms for t in self.ai_turns if t.turn_latency_ms is not None
        )
        if not latencies:
            return None
        mid = len(latencies) // 2
        if len(latencies) % 2 == 1:
            return latencies[mid]
        return int((latencies[mid - 1] + latencies[mid]) / 2)

    @property
    def max_turn_latency_ms(self) -> int | None:
        latencies = [t.turn_latency_ms for t in self.ai_turns if t.turn_latency_ms is not None]
        if not latencies:
            return None
        return max(latencies)

    @property
    def duration_seconds(self) -> int:
        return max(0, int(self._clock() - self.started_at))
