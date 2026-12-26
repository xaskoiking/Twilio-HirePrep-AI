from dataclasses import dataclass
import secrets
import time
from typing import Callable, Mapping

from twilio.request_validator import RequestValidator


@dataclass
class _TokenRecord:
    call_sid: str
    expires_at: float


class StreamTokenStore:
    """In-memory single-use, short-lived stream token store (Milestone 1, max-instances=1)."""

    def __init__(self, ttl_seconds: int = 60, clock: Callable[[], float] | None = None) -> None:
        self._ttl_seconds = ttl_seconds
        self._clock = clock or time.monotonic
        self._tokens: dict[str, _TokenRecord] = {}

    def _prune_expired(self, now: float) -> None:
        expired = [tok for tok, rec in self._tokens.items() if rec.expires_at <= now]
        for tok in expired:
            self._tokens.pop(tok, None)

    def issue(self, call_sid: str) -> str:
        now = self._clock()
        self._prune_expired(now)
        token = secrets.token_urlsafe(32)
        self._tokens[token] = _TokenRecord(call_sid=call_sid, expires_at=now + self._ttl_seconds)
        return token

    def consume(self, token: str | None, call_sid: str | None) -> bool:
        """Atomically verify and burn a token. Returns True only once for matching call_sid."""
        if not token or not call_sid:
            return False
        now = self._clock()
        self._prune_expired(now)
        record = self._tokens.pop(token, None)
        if record is None:
            return False
        if record.expires_at <= now:
            return False
        return secrets.compare_digest(record.call_sid, call_sid)


def validate_twilio_signature(
    url: str,
    params: Mapping[str, str],
    signature: str | None,
    auth_token: str,
) -> bool:
    """Verify Twilio X-Twilio-Signature against canonical PUBLIC_BASE_URL."""
    if not signature or not auth_token:
        return False
    validator = RequestValidator(auth_token)
    return bool(validator.validate(url, dict(params), signature))
