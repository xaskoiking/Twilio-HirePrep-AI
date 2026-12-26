from fastapi import APIRouter, Depends, HTTPException, Request, Response
from twilio.twiml.voice_response import Connect, Gather, Stream, VoiceResponse

from app.config import Settings, get_settings
from app.logging_utils import log_event
from app.telephony.security import StreamTokenStore, validate_twilio_signature

router = APIRouter()

# Shared Milestone 1 in-memory token store (requires --max-instances=1 until Firestore in M2).
stream_token_store = StreamTokenStore(ttl_seconds=60)


async def _verify_twilio_form(request: Request, settings: Settings, path: str) -> dict[str, str]:
    form = await request.form()
    params = {k: str(v) for k, v in form.items()}
    if settings.enable_twilio_signature_check:
        sig = request.headers.get("X-Twilio-Signature")
        canonical_url = settings.canonical_http_url(path)
        if not validate_twilio_signature(canonical_url, params, sig, settings.twilio_auth_token):
            log_event("twilio_signature_rejected", severity="WARNING", path=path)
            raise HTTPException(status_code=403, detail="Invalid Twilio signature")
    return params


def _twiml_response(vr: VoiceResponse) -> Response:
    return Response(content=str(vr), media_type="application/xml")


@router.post("/incoming-call")
async def incoming_call(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    """Entrypoint for inbound calls: AI & recording disclosure + Press-1 consent before streaming."""
    params = await _verify_twilio_form(request, settings, "/incoming-call")
    call_sid = params.get("CallSid", "unknown")
    log_event("incoming_call_received", call_id=call_sid)

    vr = VoiceResponse()
    gather = Gather(
        num_digits=1,
        action=settings.canonical_http_url("/gather-confirm"),
        method="POST",
        timeout=10,
    )
    gather.say(
        "Hello, this is Twilio HirePrep AI, an automated interview practice coach. "
        "This call uses AI and may be recorded for your practice report. "
        "Press 1 to begin your practice session.",
        voice="Polly.Joanna-Neural",
    )
    vr.append(gather)
    vr.say("We did not receive a confirmation. Goodbye.", voice="Polly.Joanna-Neural")
    vr.hangup()
    return _twiml_response(vr)


@router.post("/gather-confirm")
async def gather_confirm(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    """Open Media Streams only after caller presses 1; issue single-use <Parameter> token."""
    params = await _verify_twilio_form(request, settings, "/gather-confirm")
    call_sid = params.get("CallSid", "unknown")
    digits = params.get("Digits", "").strip()

    vr = VoiceResponse()
    if digits != "1":
        log_event("gather_declined", call_id=call_sid)
        vr.say("No problem. Goodbye.", voice="Polly.Joanna-Neural")
        vr.hangup()
        return _twiml_response(vr)

    token = stream_token_store.issue(call_sid)
    log_event("gather_confirmed", call_id=call_sid)

    connect = Connect()
    stream = Stream(url=settings.media_stream_ws_url)
    stream.parameter(name="stream_token", value=token)
    stream.parameter(name="call_sid", value=call_sid)
    connect.append(stream)
    vr.append(connect)
    # S2: Play a polite closing line whenever the stream closes (including on error).
    vr.say("Thanks for practicing. Goodbye.", voice="Polly.Joanna-Neural")
    vr.hangup()
    return _twiml_response(vr)


@router.post("/outbound-call")
async def outbound_call(settings: Settings = Depends(get_settings)) -> dict[str, str]:
    """Disabled in Milestone 1 until Firestore runtime access code and transaction caps exist."""
    if not settings.enable_outbound:
        raise HTTPException(
            status_code=403,
            detail="Outbound calling is disabled in Milestone 1 until abuse caps are enabled.",
        )
    raise HTTPException(status_code=501, detail="Outbound calling is implemented in Milestone 2.")


@router.post("/call-status")
async def call_status(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    """Receive Twilio status callbacks (logs safe operational metadata only)."""
    params = await _verify_twilio_form(request, settings, "/call-status")
    call_sid = params.get("CallSid", "unknown")
    status = params.get("CallStatus", "unknown")
    duration = params.get("CallDuration")
    log_event(
        "twilio_call_status",
        call_id=call_sid,
        call_status=status,
        duration_sec=int(duration) if duration and duration.isdigit() else None,
    )
    return {"status": "ok"}
