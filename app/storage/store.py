"""Call sessions, abuse limits and stream tokens (B1, B2, B4, B8, B9).

Collections: config, sessions, resumes, requests, attempts, counters, slots, tokens.
Every document except config/runtime and slots/active has `expires_at` for Firestore TTL.
TTL deletion can lag, so expiry is always checked here as well.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import hashlib
import hmac
import secrets
from typing import Any, Callable

from fastapi import Depends

from app.config import Settings, get_settings
from app.storage.backend import Docs, DocumentBackend, FirestoreBackend, MemoryBackend

CONFIG_PATH = "config/runtime"
SLOTS_PATH = "slots/active"

DEFAULT_DAILY_CALL_CAP = 20
DEFAULT_PER_NUMBER_DAILY_CAP = 3
DEFAULT_MAX_CONCURRENT_CALLS = 3

ATTEMPT_WINDOW_SECONDS = 15 * 60
MAX_WRONG_CODES_PER_VISITOR = 5
MAX_WRONG_CODES_OVERALL = 100

SESSION_TTL = timedelta(days=7)
RESUME_TTL = timedelta(hours=24)
REQUEST_TTL = timedelta(hours=24)
# Ringing, disclosure and keypress happen before the 5-minute conversation starts.
CALL_SETUP_SECONDS = 120

# Status only moves forward: Twilio callbacks can arrive out of order.
STATUS_RANK = {
    "reserved": 0,
    "dialing": 1,
    "ringing": 2,
    "answered": 3,
    "interviewing": 4,
    "completed": 5,
    "busy": 5,
    "no_answer": 5,
    "failed": 5,
    "canceled": 5,
}
TERMINAL_RANK = 5


class ReserveOutcome(Enum):
    RESERVED = "reserved"
    DUPLICATE = "duplicate"
    DISABLED = "disabled"
    LOCKED_OUT = "locked_out"
    BAD_CODE = "bad_code"
    DAILY_CAP = "daily_cap"
    NUMBER_CAP = "number_cap"
    BUSY = "busy"


@dataclass(frozen=True)
class SessionDetails:
    role: str
    round: str
    difficulty: str
    topics: str = ""
    resume_text: str = ""
    candidate_name: str = ""
    max_call_seconds: int = 300


@dataclass(frozen=True)
class Reservation:
    outcome: ReserveOutcome
    session_id: str | None = None


@dataclass(frozen=True)
class StreamGrant:
    call_sid: str
    session_id: str | None = None

    @property
    def slot_key(self) -> str:
        return self.session_id or self.call_sid


def keyed_hash(key: str, purpose: str, value: str) -> str:
    """HMAC so stored values can't be reversed by guessing phone numbers, IPs or codes."""
    return hmac.new(key.encode(), f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _live_slots(doc: dict[str, Any] | None, now: datetime) -> dict[str, datetime]:
    return {k: exp for k, exp in ((doc or {}).get("slots") or {}).items() if exp > now}


class CallStore:
    def __init__(
        self,
        backend: DocumentBackend,
        hash_key: str = "",
        max_call_seconds: int = 300,
        token_ttl_seconds: int = 60,
        default_max_concurrent: int = DEFAULT_MAX_CONCURRENT_CALLS,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._backend = backend
        self._hash_key = hash_key
        self._max_call_seconds = max_call_seconds
        self._token_ttl = timedelta(seconds=token_ttl_seconds)
        self._default_max_concurrent = default_max_concurrent
        self._clock = clock

    def _slot_expiry(self, now: datetime) -> datetime:
        return now + timedelta(seconds=self._max_call_seconds + CALL_SETUP_SECONDS)

    async def reserve_call(
        self,
        *,
        visitor: str,
        phone_e164: str,
        request_id: str,
        details: SessionDetails,
    ) -> Reservation:
        """Check every limit and count the call in one transaction before dialing."""
        if not self._hash_key:
            return Reservation(ReserveOutcome.DISABLED)

        now = self._clock()
        day = now.strftime("%Y%m%d")
        request_path = f"requests/{keyed_hash(self._hash_key, 'request', request_id)}"
        day_path = f"counters/{day}-total"
        number_path = f"counters/{day}-{keyed_hash(self._hash_key, 'phone', phone_e164)}"
        session_id = secrets.token_hex(16)

        def _decide(docs: Docs) -> tuple[Reservation, Docs]:
            config = docs[CONFIG_PATH] or {}
            # Fail closed: a missing config document means outbound calling is off.
            if config.get("outbound_enabled") is not True:
                return Reservation(ReserveOutcome.DISABLED), {}

            previous = docs[request_path]
            if previous:
                return Reservation(ReserveOutcome.DUPLICATE, previous["session_id"]), {}

            day_count = (docs[day_path] or {}).get("count", 0)
            if day_count >= config.get("daily_call_cap", DEFAULT_DAILY_CALL_CAP):
                return Reservation(ReserveOutcome.DAILY_CAP), {}
            number_count = (docs[number_path] or {}).get("count", 0)
            if number_count >= config.get("per_number_daily_cap", DEFAULT_PER_NUMBER_DAILY_CAP):
                return Reservation(ReserveOutcome.NUMBER_CAP), {}
            slots = _live_slots(docs[SLOTS_PATH], now)
            if len(slots) >= config.get("max_concurrent_calls", self._default_max_concurrent):
                return Reservation(ReserveOutcome.BUSY), {}

            slots[session_id] = self._slot_expiry(now)
            counter_expiry = now + timedelta(days=3)
            writes: Docs = {
                day_path: {"count": day_count + 1, "expires_at": counter_expiry},
                number_path: {"count": number_count + 1, "expires_at": counter_expiry},
                SLOTS_PATH: {"slots": slots},
                request_path: {"session_id": session_id, "expires_at": now + REQUEST_TTL},
                f"sessions/{session_id}": {
                    "candidate_name": details.candidate_name,
                    "role": details.role,
                    "round": details.round,
                    "difficulty": details.difficulty,
                    "topics": details.topics,
                    "max_call_seconds": details.max_call_seconds,
                    "status": "reserved",
                    "call_sid": None,
                    "recording_blob": None,
                    "recording_deleted": False,
                    "duration_sec": None,
                    "report_status": "none",
                    "report": None,
                    "created_at": now,
                    "expires_at": now + SESSION_TTL,
                },
            }
            if details.resume_text:
                writes[f"resumes/{session_id}"] = {
                    "text": details.resume_text,
                    "expires_at": now + RESUME_TTL,
                }
            return Reservation(ReserveOutcome.RESERVED, session_id), writes

        return await self._backend.transact(
            [
                CONFIG_PATH,
                request_path,
                day_path,
                number_path,
                SLOTS_PATH,
            ],
            _decide,
        )

    async def update_session(
        self,
        session_id: str,
        *,
        call_sid: str | None = None,
        status: str | None = None,
        recording_blob: str | None = None,
        duration_sec: float | None = None,
        report_status: str | None = None,
        report: dict[str, Any] | None = None,
    ) -> bool:
        """Bind the CallSid once, move status forward, or attach recording/report fields."""
        path = f"sessions/{session_id}"
        now = self._clock()

        def _apply(docs: Docs) -> tuple[bool, Docs]:
            session = docs[path]
            if session is None or session["expires_at"] <= now:
                return False, {}
            bound = session.get("call_sid")
            if call_sid and bound and bound != call_sid:
                return False, {}
            updated = dict(session)
            if call_sid:
                updated["call_sid"] = call_sid
            if status and STATUS_RANK[status] > STATUS_RANK[session["status"]]:
                updated["status"] = status
            if recording_blob:
                updated["recording_blob"] = recording_blob
                updated["recording_deleted"] = False
            if duration_sec is not None:
                updated["duration_sec"] = round(float(duration_sec), 2)
            if report_status is not None:
                updated["report_status"] = report_status
            if report is not None:
                updated["report"] = report
            return True, ({path: updated} if updated != session else {})

        return await self._backend.transact([path], _apply)

    async def is_outbound_enabled(self) -> bool:
        """Check the live Firestore kill switch (I5)."""
        config = await self._backend.get(CONFIG_PATH) or {}
        return config.get("outbound_enabled") is True

    async def consume_precheck_quota(
        self, visitor: str, *, hourly_per_visitor: int = 5, daily_overall: int = 100
    ) -> bool:
        """Atomic rate limit for /verify-resume: 5/hr per visitor & 100/day overall (J3)."""
        if not self._hash_key:
            return False
        now = self._clock()
        hour_bucket = now.strftime("%Y%m%d%H")
        day_bucket = now.strftime("%Y%m%d")
        visitor_path = (
            f"counters/precheck-{hour_bucket}-{keyed_hash(self._hash_key, 'visitor', visitor)}"
        )
        day_path = f"counters/precheck-{day_bucket}-total"

        def _decide(docs: Docs) -> tuple[bool, Docs]:
            config = docs[CONFIG_PATH] or {}
            if config.get("outbound_enabled") is not True:
                return False, {}
            v_count = (docs[visitor_path] or {}).get("count", 0)
            d_count = (docs[day_path] or {}).get("count", 0)
            if v_count >= hourly_per_visitor or d_count >= daily_overall:
                return False, {}
            writes: Docs = {
                visitor_path: {"count": v_count + 1, "expires_at": now + timedelta(hours=2)},
                day_path: {"count": d_count + 1, "expires_at": now + timedelta(days=2)},
            }
            return True, writes

        return await self._backend.transact([CONFIG_PATH, visitor_path, day_path], _decide)

    async def get_status(self, session_id: str) -> str | None:
        session = await self._backend.get(f"sessions/{session_id}")
        if session is None or session["expires_at"] <= self._clock():
            return None
        return session["status"]

    async def get_session_public(self, session_id: str) -> dict[str, Any] | None:
        """Return safe, browser-facing session state & report (no phone, CallSid, or blob path)."""
        session = await self._backend.get(f"sessions/{session_id}")
        if session is None or session["expires_at"] <= self._clock():
            return None
        return {
            "session_id": session_id,
            "candidate_name": session.get("candidate_name", ""),
            "role": session.get("role", ""),
            "round": session.get("round", ""),
            "difficulty": session.get("difficulty", ""),
            "topics": session.get("topics", ""),
            "status": session.get("status", "reserved"),
            "report_status": session.get("report_status", "none"),
            "report": session.get("report"),
            "has_recording": bool(session.get("recording_blob"))
            and not bool(session.get("recording_deleted")),
            "recording_deleted": bool(session.get("recording_deleted")),
            "duration_sec": session.get("duration_sec"),
        }

    async def get_recording_blob(self, session_id: str) -> str | None:
        session = await self._backend.get(f"sessions/{session_id}")
        if session is None or session["expires_at"] <= self._clock():
            return None
        if session.get("recording_deleted"):
            return None
        return session.get("recording_blob")

    async def hide_recording(self, session_id: str) -> str | None:
        """Hide recording immediately while keeping recording_blob for retry until GCS confirms delete (H2)."""
        path = f"sessions/{session_id}"
        now = self._clock()

        def _hide(docs: Docs) -> tuple[str | None, Docs]:
            session = docs[path]
            if session is None or session["expires_at"] <= now:
                return None, {}
            blob = session.get("recording_blob")
            if not blob:
                return None, {}
            updated = dict(session)
            updated["recording_deleted"] = True
            return blob, {path: updated}

        return await self._backend.transact([path], _hide)

    async def finalize_recording_delete(self, session_id: str) -> None:
        """Clear recording_blob only after Cloud Storage confirms deletion (H2)."""
        path = f"sessions/{session_id}"
        now = self._clock()

        def _finalize(docs: Docs) -> tuple[None, Docs]:
            session = docs[path]
            if session is None or session["expires_at"] <= now:
                return None, {}
            updated = dict(session)
            updated["recording_blob"] = None
            updated["recording_deleted"] = True
            return None, {path: updated}

        await self._backend.transact([path], _finalize)

    async def get_details(self, session_id: str) -> SessionDetails | None:
        """Load prompt inputs. A resume past 24 hours is never returned, even if TTL lags (B9)."""
        now = self._clock()
        session = await self._backend.get(f"sessions/{session_id}")
        if session is None or session["expires_at"] <= now:
            return None
        resume = await self._backend.get(f"resumes/{session_id}")
        resume_text = resume["text"] if resume and resume["expires_at"] > now else ""
        return SessionDetails(
            role=session["role"],
            round=session["round"],
            difficulty=session["difficulty"],
            topics=session["topics"],
            resume_text=resume_text,
            candidate_name=session.get("candidate_name", ""),
            max_call_seconds=int(session.get("max_call_seconds") or 300),
        )

    async def acquire_slot(self, key: str) -> bool:
        """Take a simultaneous-call slot, or renew the one this call already holds."""
        now = self._clock()

        def _acquire(docs: Docs) -> tuple[bool, Docs]:
            limit = (docs[CONFIG_PATH] or {}).get(
                "max_concurrent_calls", self._default_max_concurrent
            )
            slots = _live_slots(docs[SLOTS_PATH], now)
            if key not in slots and len(slots) >= limit:
                return False, {}
            slots[key] = self._slot_expiry(now)
            return True, {SLOTS_PATH: {"slots": slots}}

        return await self._backend.transact([CONFIG_PATH, SLOTS_PATH], _acquire)

    async def release_slot(self, key: str) -> None:
        now = self._clock()

        def _release(docs: Docs) -> tuple[None, Docs]:
            slots = _live_slots(docs[SLOTS_PATH], now)
            if slots.pop(key, None) is None:
                return None, {}
            return None, {SLOTS_PATH: {"slots": slots}}

        await self._backend.transact([SLOTS_PATH], _release)

    async def issue_stream_token(self, call_sid: str, session_id: str | None = None) -> str:
        token = secrets.token_urlsafe(32)
        path = self._token_path(token)
        doc = {
            "call_sid": call_sid,
            "session_id": session_id,
            "expires_at": self._clock() + self._token_ttl,
        }
        await self._backend.transact([path], lambda _docs: (None, {path: doc}))
        return token

    async def consume_stream_token(
        self, token: str | None, call_sid: str | None
    ) -> StreamGrant | None:
        """Verify and burn a token in one transaction. Any attempt burns it."""
        if not token or not call_sid:
            return None
        path = self._token_path(token)
        now = self._clock()

        def _consume(docs: Docs) -> tuple[StreamGrant | None, Docs]:
            record = docs[path]
            if record is None:
                return None, {}
            valid = record["expires_at"] > now and record["call_sid"] == call_sid
            grant = StreamGrant(call_sid, record["session_id"]) if valid else None
            return grant, {path: None}

        return await self._backend.transact([path], _consume)

    @staticmethod
    def _token_path(token: str) -> str:
        return f"tokens/{hashlib.sha256(token.encode()).hexdigest()}"


_cached_store: CallStore | None = None


def get_store(settings: Settings = Depends(get_settings)) -> CallStore:
    global _cached_store
    if _cached_store is None:
        backend: DocumentBackend = (
            FirestoreBackend(settings.gcp_project_id)
            if settings.store_backend == "firestore"
            else MemoryBackend()
        )
        _cached_store = CallStore(
            backend,
            # Reuse TWILIO_AUTH_TOKEN as HMAC key for phone/request hashes (no extra GSM secret needed).
            hash_key=settings.twilio_auth_token,
            max_call_seconds=settings.max_call_seconds,
            token_ttl_seconds=settings.stream_token_ttl_seconds,
            default_max_concurrent=settings.max_concurrent_calls,
        )
    return _cached_store
