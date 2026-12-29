import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from twilio.twiml.voice_response import Connect, Gather, Stream, VoiceResponse

from app.config import Settings, get_settings
from app.logging_utils import log_event
from app.storage.store import STATUS_RANK, TERMINAL_RANK, CallStore, get_store
from app.telephony.security import validate_twilio_signature

router = APIRouter()

VOICE = "Polly.Joanna-Neural"
SESSION_ID_PATTERN = re.compile(r"[0-9a-f]{32}")

TWILIO_STATUS = {
    "queued": "dialing",
    "initiated": "dialing",
    "ringing": "ringing",
    "in-progress": "answered",
    "completed": "completed",
    "busy": "busy",
    "no-answer": "no_answer",
    "failed": "failed",
    "canceled": "canceled",
}


async def _verify_twilio_form(request: Request, settings: Settings, path: str) -> dict[str, str]:
    form = await request.form()
    params = {k: str(v) for k, v in form.items()}
    if settings.enable_twilio_signature_check:
        sig = request.headers.get("X-Twilio-Signature")
        # Twilio signs the full URL, including the query string.
        query = f"?{request.url.query}" if request.url.query else ""
        canonical_url = settings.canonical_http_url(path) + query
        if not validate_twilio_signature(canonical_url, params, sig, settings.twilio_auth_token):
            log_event("twilio_signature_rejected", severity="WARNING", path=path)
            raise HTTPException(status_code=403, detail="Invalid Twilio signature")
    return params


def _session_id(request: Request) -> str | None:
    """Session ID from our own signed webhook URL; None for inbound calls."""
    value = request.query_params.get("session_id")
    if value is None:
        return None
    if not SESSION_ID_PATTERN.fullmatch(value):
        raise HTTPException(status_code=400, detail="Invalid session")
    return value


def _twiml_response(vr: VoiceResponse) -> Response:
    return Response(content=str(vr), media_type="application/xml")


def _say_and_hang_up(text: str) -> Response:
    vr = VoiceResponse()
    vr.say(text, voice=VOICE)
    vr.hangup()
    return _twiml_response(vr)


def _disclosure(
    settings: Settings,
    session_id: str | None = None,
    *,
    session_type: str = "practice",
    organizer_name: str = "",
    role: str = "",
) -> Response:
    """AI and recording disclosure, then Press 1 before any audio is streamed (P4)."""
    query = f"?session_id={session_id}" if session_id else ""
    vr = VoiceResponse()
    gather = Gather(
        num_digits=1,
        action=settings.canonical_http_url("/gather-confirm") + query,
        method="POST",
        timeout=10,
    )
    if session_type == "screening":
        org = organizer_name or "the hiring team"
        # R1: Never read role aloud; explicitly state the caller-provided name is unverified.
        gather.say(
            "Hello. This is an automated AI screening call from Twilio HirePrep AI. "
            f"The person who requested it gave the name {org}. "
            "This call is recorded, and the recording and a summary will be shared with them. "
            "Press 1 to agree and begin, or hang up now.",
            voice=VOICE,
        )
    else:
        gather.say(
            "Hello, this is Twilio HirePrep AI, an automated interview practice coach. "
            "This call uses AI and is recorded for your practice report. "
            "Press 1 to begin your practice session.",
            voice=VOICE,
        )
    vr.append(gather)
    vr.say("We did not receive a confirmation. Goodbye.", voice=VOICE)
    vr.hangup()
    return _twiml_response(vr)


@router.post("/incoming-call")
async def incoming_call(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    """Inbound calls are always cold: no lookup by caller ID (B12)."""
    params = await _verify_twilio_form(request, settings, "/incoming-call")
    log_event("incoming_call_received", call_id=params.get("CallSid", "unknown"))
    return _disclosure(settings)


@router.post("/outbound-answer")
async def outbound_answer(
    request: Request,
    settings: Settings = Depends(get_settings),
    store: CallStore = Depends(get_store),
) -> Response:
    """Twilio fetches this when the person answers, possibly before calls.create() returns."""
    params = await _verify_twilio_form(request, settings, "/outbound-answer")
    call_sid = params.get("CallSid", "")
    session_id = _session_id(request)
    if (
        not session_id
        or not call_sid
        or not await store.update_session(session_id, call_sid=call_sid, status="answered")
    ):
        log_event("outbound_session_mismatch", severity="WARNING", call_id=call_sid)
        return _say_and_hang_up("Sorry, this practice session is no longer available. Goodbye.")
    log_event("outbound_call_answered", call_id=call_sid)
    # R6: Never fall back to practice disclosure if session read fails.
    try:
        session = await store.get_session_public(session_id)
    except Exception as exc:
        log_event(
            "outbound_session_read_failed",
            severity="WARNING",
            call_id=call_sid,
            error_type=type(exc).__name__,
        )
        return _say_and_hang_up("Sorry, this session is no longer available. Goodbye.")
    if session is None:
        return _say_and_hang_up("Sorry, this session is no longer available. Goodbye.")
    if session.get("session_type") == "screening":
        return _disclosure(
            settings,
            session_id,
            session_type="screening",
            organizer_name=str(session.get("organizer_name") or ""),
        )
    return _disclosure(settings, session_id)


@router.post("/gather-confirm")
async def gather_confirm(
    request: Request,
    settings: Settings = Depends(get_settings),
    store: CallStore = Depends(get_store),
) -> Response:
    """Open Media Streams only after caller presses 1; issue single-use <Parameter> token."""
    params = await _verify_twilio_form(request, settings, "/gather-confirm")
    call_sid = params.get("CallSid", "unknown")
    digits = params.get("Digits", "").strip()
    session_id = _session_id(request)

    if digits != "1":
        log_event("gather_declined", call_id=call_sid)
        # F2: free the slot now instead of waiting for Twilio's status callback.
        if session_id and await store.update_session(
            session_id, call_sid=call_sid, status="canceled"
        ):
            await store.release_slot(session_id)
        return _say_and_hang_up("No problem. Goodbye.")

    if session_id and not await store.update_session(
        session_id, call_sid=call_sid, status="interviewing"
    ):
        log_event("outbound_session_mismatch", severity="WARNING", call_id=call_sid)
        return _say_and_hang_up("Sorry, this practice session is no longer available. Goodbye.")

    if not await store.acquire_slot(session_id or call_sid):
        log_event("call_slots_full", severity="WARNING", call_id=call_sid)
        return _say_and_hang_up("Sorry, all practice lines are busy. Please try again shortly.")

    token = await store.issue_stream_token(call_sid, session_id)
    log_event("gather_confirmed", call_id=call_sid)

    vr = VoiceResponse()
    connect = Connect()
    stream = Stream(url=settings.media_stream_ws_url)
    stream.parameter(name="stream_token", value=token)
    stream.parameter(name="call_sid", value=call_sid)
    connect.append(stream)
    vr.append(connect)
    # S2, P4 & R6: Never fail a confirmed call if closing-line lookup hiccups.
    closing = "Thank you for your time. Goodbye."
    if session_id:
        try:
            session = await store.get_session_public(session_id)
            if session and session.get("session_type") == "practice":
                closing = "Thanks for practicing. Goodbye."
        except Exception:
            pass
    else:
        closing = "Thanks for practicing. Goodbye."
    vr.say(closing, voice=VOICE)
    vr.hangup()
    return _twiml_response(vr)


@router.post("/call-status")
async def call_status(
    request: Request,
    settings: Settings = Depends(get_settings),
    store: CallStore = Depends(get_store),
) -> dict[str, str]:
    """Receive Twilio status callbacks (logs safe operational metadata only)."""
    params = await _verify_twilio_form(request, settings, "/call-status")
    call_sid = params.get("CallSid", "unknown")
    twilio_status = params.get("CallStatus", "unknown")
    duration = params.get("CallDuration")
    log_event(
        "twilio_call_status",
        call_id=call_sid,
        call_status=twilio_status,
        duration_sec=int(duration) if duration and duration.isdigit() else None,
    )

    status = TWILIO_STATUS.get(twilio_status)
    if status is None:
        return {"status": "ok"}
    session_id = _session_id(request)
    if session_id and not await store.update_session(session_id, call_sid=call_sid, status=status):
        return {"status": "ignored"}
    if STATUS_RANK[status] == TERMINAL_RANK:
        await store.release_slot(session_id or call_sid)
    return {"status": "ok"}
