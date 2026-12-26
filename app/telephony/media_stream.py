from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.config import Settings, get_settings
from app.logging_utils import log_event
from app.telephony.routes import stream_token_store
from app.telephony.security import validate_twilio_signature
from app.voice.bridge import VoiceBridge
from app.voice.gemini_live import GeminiLiveClient

router = APIRouter()


class ActiveCallLimiter:
    """In-memory concurrent call cap for Milestone 1 (S5; Firestore transactions in M2)."""

    def __init__(self) -> None:
        self._active = 0

    def try_acquire(self, max_calls: int) -> bool:
        if self._active >= max_calls:
            return False
        self._active += 1
        return True

    def release(self) -> None:
        if self._active > 0:
            self._active -= 1

    @property
    def active_count(self) -> int:
        return self._active


active_call_limiter = ActiveCallLimiter()


@router.websocket("/media-stream")
async def media_stream(
    websocket: WebSocket,
    settings: Settings = Depends(get_settings),
) -> None:
    """Twilio Media Streams WebSocket endpoint (A5, S4, S5)."""
    # S4: Always evaluate whether WS X-Twilio-Signature would pass (never log the signature value).
    sig = websocket.headers.get("x-twilio-signature")
    ws_url = settings.media_stream_ws_url
    sig_valid = validate_twilio_signature(ws_url, {}, sig, settings.twilio_auth_token)
    log_event(
        "ws_signature_evaluated",
        would_pass=sig_valid,
        enforced=settings.enable_ws_signature_check,
    )
    if settings.enable_ws_signature_check and not sig_valid:
        log_event("ws_signature_rejected", severity="WARNING")
        await websocket.close(code=1008)
        return

    # S5: Enforce concurrent call cap before accepting/opening Gemini.
    if not active_call_limiter.try_acquire(settings.max_concurrent_calls):
        log_event(
            "ws_concurrency_limit_reached",
            severity="WARNING",
            max_concurrent_calls=settings.max_concurrent_calls,
        )
        await websocket.close(code=1013)
        return

    await websocket.accept()

    bridge = VoiceBridge(
        twilio_ws=websocket,
        token_store=stream_token_store,
        gemini_factory=lambda: GeminiLiveClient(
            api_key=settings.gemini_api_key,
            model=settings.gemini_live_model,
        ),
        max_call_seconds=settings.max_call_seconds,
        wrap_up_seconds=settings.wrap_up_seconds,
    )

    try:
        await bridge.run()
    except WebSocketDisconnect:
        log_event("twilio_ws_disconnected", call_id=bridge.call_sid)
    except Exception as exc:
        log_event(
            "media_stream_error",
            severity="ERROR",
            call_id=bridge.call_sid,
            error_type=type(exc).__name__,
        )
    finally:
        await bridge.close()
        active_call_limiter.release()
