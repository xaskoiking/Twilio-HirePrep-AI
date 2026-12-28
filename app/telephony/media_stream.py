import asyncio

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.config import Settings, get_settings
from app.interview.evaluator import evaluate_interview
from app.interview.prompts import COLD_SCRIPT, CallScript, build_script
from app.logging_utils import log_event
from app.storage.store import CallStore, StreamGrant, get_store
from app.telephony.security import validate_twilio_signature
from app.voice.bridge import VoiceBridge
from app.voice.gemini_live import GeminiLiveClient
from app.voice.recorder import StereoCallRecorder, upload_recording

router = APIRouter()


class ActiveCallLimiter:
    """Per-process connection cap (S5). The shared call cap is CallStore.acquire_slot."""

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
    store: CallStore = Depends(get_store),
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

    loaded_details = None

    async def load_script(grant: StreamGrant) -> CallScript:
        nonlocal loaded_details
        if grant.session_id is None:
            return COLD_SCRIPT

        async def _mark_pending() -> None:
            try:
                await store.update_session(
                    grant.session_id,
                    call_sid=grant.call_sid,
                    status="interviewing",
                    report_status="pending",
                )
            except Exception as exc:
                log_event(
                    "report_pending_mark_failed",
                    severity="WARNING",
                    call_id=grant.call_sid,
                    error_type=type(exc).__name__,
                )

        # I7: Mark report pending in parallel with get_details so call startup is never delayed.
        details, _ = await asyncio.gather(
            store.get_details(grant.session_id),
            _mark_pending(),
        )
        loaded_details = details
        return build_script(details) if details else COLD_SCRIPT

    recorder = StereoCallRecorder() if settings.gcs_recordings_bucket else None
    bridge = VoiceBridge(
        twilio_ws=websocket,
        token_store=store,
        load_script=load_script,
        gemini_factory=lambda system_prompt: GeminiLiveClient(
            api_key=settings.gemini_api_key,
            model=settings.gemini_live_model,
            system_prompt=system_prompt,
        ),
        max_call_seconds=settings.max_call_seconds,
        wrap_up_seconds=settings.wrap_up_seconds,
        recorder=recorder,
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
        if bridge.grant is not None:
            # Release the concurrent call slot immediately so post-call grading doesn't block new calls.
            try:
                await store.release_slot(bridge.grant.slot_key)
            except Exception as exc:
                log_event(
                    "slot_release_failed",
                    severity="WARNING",
                    call_id=bridge.call_sid,
                    error_type=type(exc).__name__,
                )

        if recorder is not None and bridge.grant is not None:
            duration_sec = recorder.duration_seconds
            caller_wav, ai_wav = recorder.to_mono_wav_pair()
            has_eval_audio = bool(caller_wav and ai_wav and duration_sec >= 3.0)
            session_id = bridge.grant.session_id

            # H1: Move report_status to analyzing BEFORE uploading so UI never gives up early.
            if session_id:
                try:
                    await store.update_session(
                        session_id,
                        call_sid=bridge.call_sid,
                        duration_sec=duration_sec,
                        report_status="analyzing" if has_eval_audio else "none",
                    )
                except Exception as exc:
                    log_event(
                        "report_analyzing_mark_failed",
                        severity="WARNING",
                        call_id=bridge.call_sid,
                        error_type=type(exc).__name__,
                    )

            blob_name = await upload_recording(
                settings.gcs_recordings_bucket, recorder, call_sid=bridge.call_sid
            )
            if session_id and blob_name:
                try:
                    await store.update_session(
                        session_id,
                        call_sid=bridge.call_sid,
                        recording_blob=blob_name,
                        duration_sec=duration_sec,
                    )
                except Exception as exc:
                    log_event(
                        "recording_link_failed",
                        severity="WARNING",
                        call_id=bridge.call_sid,
                        error_type=type(exc).__name__,
                    )

            if session_id and has_eval_audio:
                report = await evaluate_interview(
                    api_key=settings.gemini_api_key,
                    model=settings.gemini_eval_model,
                    caller_wav=caller_wav,
                    ai_wav=ai_wav,
                    duration_sec=duration_sec,
                    details=loaded_details,
                    call_sid=bridge.call_sid,
                )
                try:
                    await store.update_session(
                        session_id,
                        call_sid=bridge.call_sid,
                        report_status="ready" if report else "failed",
                        report=report,
                    )
                except Exception as exc:
                    log_event(
                        "report_save_failed",
                        severity="WARNING",
                        call_id=bridge.call_sid,
                        error_type=type(exc).__name__,
                    )
        elif bridge.grant is not None and bridge.grant.session_id:
            # No recorder configured: ensure pending status resolves cleanly to none (H1).
            try:
                await store.update_session(
                    bridge.grant.session_id,
                    call_sid=bridge.call_sid,
                    report_status="none",
                )
            except Exception:
                pass
