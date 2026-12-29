"""In-memory short-term call scheduler for Hiring Manager multi-associate batches (P1-P3, P6).

- Phone numbers live ONLY inside the pending asyncio.Task closure and are never written
  to Firestore or logs.
- Enforces a global cap of MAX_PENDING_SCHEDULED pending tasks synchronously (no await
  between check and reservation).
- Re-checks `claim_scheduled` atomically at dial time; if all 3 lines are busy, retries
  every `retry_interval_seconds` for up to `max_wait_seconds` (10 min) before marking missed.
"""

import asyncio
from typing import Any

from app.logging_utils import log_event
from app.storage.store import CallStore
from app.telephony.dialer import DialRejected, Dialer

MAX_PENDING_SCHEDULED = 5
RETRY_INTERVAL_SECONDS = 15.0
MAX_WAIT_PAST_SCHEDULE_SECONDS = 600.0


class CallScheduler:
    def __init__(
        self,
        *,
        max_pending: int = MAX_PENDING_SCHEDULED,
        retry_interval_seconds: float = RETRY_INTERVAL_SECONDS,
        max_wait_seconds: float = MAX_WAIT_PAST_SCHEDULE_SECONDS,
    ) -> None:
        self._max_pending = max_pending
        self._retry_interval = retry_interval_seconds
        self._max_wait = max_wait_seconds
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._reserved_count = 0

    @property
    def pending_count(self) -> int:
        return self._reserved_count

    def try_reserve_capacity(self) -> bool:
        """Synchronously reserve a scheduler slot (no await between check and increment, P6)."""
        if self._reserved_count >= self._max_pending:
            return False
        self._reserved_count += 1
        return True

    def release_capacity(self) -> None:
        if self._reserved_count > 0:
            self._reserved_count -= 1

    def enqueue(
        self,
        *,
        session_id: str,
        phone_e164: str,
        delay_seconds: float,
        store: CallStore,
        dialer: Dialer,
        capacity_already_reserved: bool = False,
    ) -> bool:
        """Start the background timer task for a scheduled call. Phone stays in RAM only."""
        if session_id in self._tasks:
            if capacity_already_reserved:
                self.release_capacity()
            return False
        if not capacity_already_reserved and not self.try_reserve_capacity():
            return False

        async def _runner() -> None:
            try:
                if delay_seconds > 0:
                    await asyncio.sleep(delay_seconds)

                waited = 0.0
                while True:
                    # R4: Retry transient storage errors on the same 15s schedule.
                    try:
                        outcome = await store.claim_scheduled(session_id)
                    except Exception as exc:
                        log_event(
                            "scheduled_claim_retry",
                            severity="WARNING",
                            error_type=type(exc).__name__,
                        )
                        outcome = "busy"
                    if outcome == "claimed":
                        try:
                            call_sid = await dialer.place_call(phone_e164, session_id)
                        except DialRejected as exc:
                            log_event(
                                "scheduled_dial_rejected",
                                severity="ERROR",
                                twilio_code=str(exc),
                            )
                            await store.update_session(session_id, status="failed")
                            await store.release_slot(session_id)
                            return
                        except Exception as exc:
                            log_event(
                                "scheduled_dial_unknown",
                                severity="ERROR",
                                error_type=type(exc).__name__,
                            )
                            return

                        log_event("scheduled_call_placed", call_id=call_sid)
                        try:
                            await store.update_session(
                                session_id, call_sid=call_sid, status="dialing"
                            )
                        except Exception as exc:
                            log_event(
                                "scheduled_bind_failed",
                                severity="WARNING",
                                error_type=type(exc).__name__,
                            )
                        return

                    if outcome == "busy":
                        if waited >= self._max_wait:
                            log_event("scheduled_call_missed")
                            await store.mark_scheduled_missed(session_id)
                            return
                        step = min(self._retry_interval, self._max_wait - waited)
                        await asyncio.sleep(step)
                        waited += step
                        continue

                    # "disabled" or "not_scheduled" (already canceled/expired)
                    log_event("scheduled_call_skipped", reason=outcome)
                    return
            except asyncio.CancelledError:
                return
            except Exception as exc:
                log_event(
                    "scheduled_task_error",
                    severity="ERROR",
                    error_type=type(exc).__name__,
                )
            finally:
                self._tasks.pop(session_id, None)
                self.release_capacity()

        task = asyncio.create_task(_runner(), name=f"sched-{session_id[:8]}")
        self._tasks[session_id] = task
        return True

    def cancel_task(self, session_id: str) -> bool:
        task = self._tasks.get(session_id)
        if task is not None and not task.done():
            task.cancel()
            return True
        return False

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._reserved_count = 0


_default_scheduler = CallScheduler()


def get_scheduler() -> CallScheduler:
    return _default_scheduler
