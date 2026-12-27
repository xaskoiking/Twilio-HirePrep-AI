"""Outbound dialing through Twilio's REST API (B5)."""

import asyncio
from typing import Protocol

from fastapi import Depends
from twilio.base.exceptions import TwilioRestException
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client

from app.config import Settings, get_settings
from app.storage.store import CALL_SETUP_SECONDS

RING_TIMEOUT_SECONDS = 30


class DialRejected(Exception):
    """Twilio definitely refused the call, so nobody's phone will ring."""


class Dialer(Protocol):
    async def place_call(self, to: str, session_id: str) -> str: ...


class TwilioDialer:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _create(self, to: str, session_id: str) -> str:
        s = self._settings
        client = Client(
            s.twilio_account_sid, s.twilio_auth_token, http_client=TwilioHttpClient(timeout=10)
        )
        call = client.calls.create(
            to=to,
            from_=s.twilio_phone_number,
            url=s.canonical_http_url(f"/outbound-answer?session_id={session_id}"),
            method="POST",
            status_callback=s.canonical_http_url(f"/call-status?session_id={session_id}"),
            status_callback_method="POST",
            status_callback_event=["ringing", "answered", "completed"],
            timeout=RING_TIMEOUT_SECONDS,
            # Twilio ends the call itself if our own timers ever fail.
            time_limit=s.max_call_seconds + CALL_SETUP_SECONDS,
        )
        return call.sid

    async def place_call(self, to: str, session_id: str) -> str:
        # Twilio's client blocks; a worker thread keeps live call audio flowing.
        try:
            return await asyncio.to_thread(self._create, to, session_id)
        except TwilioRestException as exc:
            if 400 <= exc.status < 500:
                raise DialRejected(str(exc.code)) from None
            raise


def get_dialer(settings: Settings = Depends(get_settings)) -> Dialer:
    return TwilioDialer(settings)
