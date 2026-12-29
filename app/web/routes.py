"""Practice page, "Call Me Now" and call status."""

import asyncio
import ipaddress
import json
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, StringConstraints, ValidationError, field_validator

from app.config import Settings, get_settings
from app.interview.evaluator import verify_resume_claims
from app.logging_utils import log_event
from app.storage.store import CallStore, ReserveOutcome, SessionDetails, get_store
from app.telephony.dialer import Dialer, DialRejected, get_dialer
from app.telephony.phone import normalize_destination
from app.telephony.routes import SESSION_ID_PATTERN
from app.telephony.scheduler import CallScheduler, get_scheduler
from app.voice.recorder import delete_recording, download_recording_range, get_recording_size

router = APIRouter()

STATIC_DIR = Path(__file__).parent / "static"
MAX_RESUME_CHARS = 8000
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB (B6)
MAX_PDF_PAGES = 5  # 5 pages (B6)
PDF_EXTRACT_TIMEOUT_SECONDS = 5.0  # G2: hard cap in isolated subprocess
PDF_WORKER_MEMORY_BYTES = 256 * 1024 * 1024  # I2: 256 MB cap inside PDF subprocess
# 8,000 characters can take several bytes each once JSON-encoded.
MAX_BODY_BYTES = 128 * 1024

_pdf_extract_lock = asyncio.Semaphore(1)
_precheck_active = 0
MAX_CONCURRENT_PRECHECKS = 2  # J3: cap concurrent resume scans so reports aren't starved
NO_STORE_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}

REFUSALS = {
    ReserveOutcome.DISABLED: (403, "Outbound calling is turned off right now."),
    ReserveOutcome.LOCKED_OUT: (429, "Too many wrong access codes. Try again in 15 minutes."),
    ReserveOutcome.BAD_CODE: (403, "That access code isn't right."),
    ReserveOutcome.DAILY_CAP: (429, "Today's call limit has been reached. Try again tomorrow."),
    ReserveOutcome.NUMBER_CAP: (429, "This phone number has reached today's call limit."),
    ReserveOutcome.BUSY: (503, "All practice lines are busy. Try again in a few minutes."),
}


def _text(max_length: int, min_length: int = 0) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length)


class CallRequest(BaseModel):
    request_id: UUID
    candidate_name: Annotated[str, _text(60)] = ""
    role: Annotated[str, _text(100, 1)]
    round: Literal["recruiter", "technical", "bar_raiser"]
    difficulty: Literal["soft", "hard", "tough"]
    duration_seconds: Literal[90, 300] = 300
    topics: Annotated[str, _text(300)] = ""
    resume_text: Annotated[str, _text(MAX_RESUME_CHARS)] = ""
    phone: Annotated[str, _text(32, 1)]
    consent: Literal[True]


FIELD_MESSAGES = {
    "candidate_name": "Keep your name to 60 characters.",
    "role": "Enter a target role of up to 100 characters.",
    "topics": "Keep topics to 300 characters.",
    "resume_text": f"Keep the resume to {MAX_RESUME_CHARS:,} characters.",
    "phone": "Enter a phone number.",
    "consent": "Confirm that we may call this number.",
}


def _visitor(request: Request) -> str:
    """Cloud Run appends the real client address last; earlier values can be faked."""
    forwarded = request.headers.get("x-forwarded-for", "")
    address = forwarded.split(",")[-1].strip()
    if not address:
        address = request.client.host if request.client else "unknown"
    # One IPv6 customer usually controls a whole /64.
    if address.count(":") >= 2:
        try:
            return str(ipaddress.ip_network(f"{address}/64", strict=False))
        except ValueError:
            pass
    return address


async def _read_limited_body(request: Request) -> bytes:
    """Read at most MAX_BODY_BYTES. Content-Length may be missing behind Cloud Run (F1)."""
    too_large = HTTPException(status_code=413, detail="That's too much text.")
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_BODY_BYTES:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise too_large
    return bytes(body)


async def _parse(request: Request) -> CallRequest:
    raw = await _read_limited_body(request)
    try:
        return CallRequest.model_validate(json.loads(raw))
    except ValidationError as exc:
        # Never echo submitted values back or log them.
        field = str(exc.errors()[0]["loc"][0]) if exc.errors()[0]["loc"] else ""
        detail = FIELD_MESSAGES.get(field, "Check the form and try again.")
        raise HTTPException(status_code=422, detail=detail) from None
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid request.") from None


@router.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers=PAGE_HEADERS)


@router.post("/outbound-call")
async def outbound_call(
    request: Request,
    settings: Settings = Depends(get_settings),
    store: CallStore = Depends(get_store),
    dialer: Dialer = Depends(get_dialer),
) -> dict[str, str]:
    if not settings.enable_outbound:
        raise HTTPException(status_code=403, detail=REFUSALS[ReserveOutcome.DISABLED][1])

    body = await _parse(request)
    phone = normalize_destination(body.phone, settings.allowed_regions)
    if phone is None or phone == settings.twilio_phone_number:
        regions = ", ".join(settings.allowed_regions)
        raise HTTPException(
            status_code=422,
            detail=f"Enter a full number starting with +. Countries we can call: {regions}.",
        )

    reservation = await store.reserve_call(
        visitor=_visitor(request),
        phone_e164=phone,
        request_id=str(body.request_id),
        details=SessionDetails(
            candidate_name=body.candidate_name,
            role=body.role,
            round=body.round,
            difficulty=body.difficulty,
            max_call_seconds=body.duration_seconds,
            topics=body.topics,
            resume_text=body.resume_text,
        ),
    )
    log_event("outbound_reservation", outcome=reservation.outcome.value)
    if reservation.outcome in REFUSALS:
        code, detail = REFUSALS[reservation.outcome]
        raise HTTPException(status_code=code, detail=detail)
    session_id = reservation.session_id
    assert session_id is not None
    if reservation.outcome is ReserveOutcome.DUPLICATE:
        return {"session_id": session_id}

    try:
        call_sid = await dialer.place_call(phone, session_id)
    except DialRejected as exc:
        log_event("outbound_dial_rejected", severity="ERROR", twilio_code=str(exc))
        await store.update_session(session_id, status="failed")
        await store.release_slot(session_id)
        raise HTTPException(status_code=502, detail="The call couldn't be placed.") from None
    except Exception as exc:
        # Twilio may still have placed the call, so keep the slot until it expires. Returning
        # the session lets the page follow the call instead of inviting a second one.
        log_event("outbound_dial_unknown", severity="ERROR", error_type=type(exc).__name__)
        return {"session_id": session_id}

    log_event("outbound_call_placed", call_id=call_sid)
    try:
        await store.update_session(session_id, call_sid=call_sid, status="dialing")
    except Exception as exc:
        # The phone is already ringing; the answer webhook also binds the CallSid.
        log_event("outbound_bind_failed", severity="WARNING", error_type=type(exc).__name__)
    return {"session_id": session_id}


def _extract_pdf_isolated(raw_bytes: bytes) -> tuple[str, str]:
    """Run PDF extraction in a clean standalone subprocess with 5s & 256 MB caps (G2, G3, I2, I6)."""
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "app.web.pdf_worker",
                str(MAX_PDF_PAGES),
                str(MAX_RESUME_CHARS),
            ],
            input=raw_bytes,
            capture_output=True,
            timeout=PDF_EXTRACT_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ("timeout", "That PDF took too long to read. Try pasting the text instead.")
    except Exception:
        return ("error", "Could not read that PDF file.")

    try:
        result = json.loads(proc.stdout.decode("utf-8"))
    except Exception:
        return ("error", "Could not read that PDF file.")
    if result.get("status") == "ok":
        return ("ok", str(result.get("text", "")))
    return ("error", str(result.get("detail") or "Could not read that PDF file."))


@router.post("/extract-resume")
async def extract_resume(
    request: Request,
    settings: Settings = Depends(get_settings),
    store: CallStore = Depends(get_store),
) -> JSONResponse:
    """Extract text from a raw PDF or UTF-8 TXT body in an isolated process (B6, G2, G3, I2-I6)."""
    if not settings.enable_outbound or not await store.is_outbound_enabled():
        raise HTTPException(status_code=403, detail=REFUSALS[ReserveOutcome.DISABLED][1])

    # I3: Read raw file body directly (no multipart parser on the audio event loop!).
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Resume file must be 2 MB or smaller.")
    buf = bytearray()
    async for chunk in request.stream():
        buf.extend(chunk)
        if len(buf) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Resume file must be 2 MB or smaller.")

    raw_bytes = bytes(buf)
    if not raw_bytes:
        raise HTTPException(status_code=422, detail="Upload a PDF or TXT file.")

    is_pdf = raw_bytes.startswith(b"%PDF-")
    if is_pdf:
        # I4: Never queue unbounded PDF uploads; return 503 immediately if worker is busy.
        if _pdf_extract_lock.locked():
            raise HTTPException(
                status_code=503, detail="Resume reader is busy. Try again in a few seconds."
            )
        async with _pdf_extract_lock:
            status_code_tag, payload_text = await asyncio.to_thread(
                _extract_pdf_isolated, raw_bytes
            )
        if status_code_tag != "ok":
            raise HTTPException(status_code=422, detail=payload_text)
        text = payload_text
    else:
        # I3: Accept non-PDF only if valid UTF-8 text without NUL bytes.
        if b"\x00" in raw_bytes:
            raise HTTPException(status_code=422, detail="Upload a PDF or TXT file.")
        try:
            text = raw_bytes.decode("utf-8").strip()
        except UnicodeDecodeError:
            raise HTTPException(status_code=422, detail="Upload a PDF or TXT file.") from None

    if not text:
        raise HTTPException(status_code=422, detail="No readable text found in that file.")

    truncated = len(text) > MAX_RESUME_CHARS
    return JSONResponse(
        {"text": text[:MAX_RESUME_CHARS], "truncated": truncated},
        headers=NO_STORE_HEADERS,
    )


class VerifyResumeRequest(BaseModel):
    role: Annotated[str, _text(100)] = ""
    resume_text: Annotated[str, _text(MAX_RESUME_CHARS, 20)]


@router.post("/verify-resume")
async def verify_resume(
    request: Request,
    settings: Settings = Depends(get_settings),
    store: CallStore = Depends(get_store),
) -> JSONResponse:
    """Rate-limited pre-call technical & consistency scan on resume text (J2, J3, J4, K1)."""
    global _precheck_active
    if not settings.enable_outbound or not await store.is_outbound_enabled():
        raise HTTPException(status_code=403, detail=REFUSALS[ReserveOutcome.DISABLED][1])
    if _precheck_active >= MAX_CONCURRENT_PRECHECKS:
        raise HTTPException(
            status_code=503, detail="Resume scanner is busy. Try again in a few seconds."
        )
    # K1: Increment synchronously right after the check (no await between check and increment).
    _precheck_active += 1
    try:
        raw = await _read_limited_body(request)
        try:
            body = VerifyResumeRequest.model_validate(json.loads(raw))
        except (ValidationError, ValueError):
            raise HTTPException(
                status_code=422, detail="Enter at least 20 characters of resume text."
            ) from None

        allowed = await store.consume_precheck_quota(_visitor(request))
        if not allowed:
            raise HTTPException(
                status_code=429, detail="Resume scan limit reached. Try again later."
            )

        result = await verify_resume_claims(
            api_key=settings.gemini_api_key,
            model=settings.gemini_eval_model,
            role=body.role,
            resume_text=body.resume_text,
        )
    finally:
        _precheck_active = max(0, _precheck_active - 1)

    if result is None:
        raise HTTPException(
            status_code=503, detail="Resume scan unavailable right now—you can still start your call."
        )
    return JSONResponse(result, headers=NO_STORE_HEADERS)


@router.get("/session-status/{session_id}")
async def session_status(
    session_id: str, store: CallStore = Depends(get_store)
) -> JSONResponse:
    session = (
        await store.get_session_public(session_id)
        if SESSION_ID_PATTERN.fullmatch(session_id)
        else None
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    return JSONResponse(
        {
            "status": session["status"],
            "report_status": session["report_status"],
            "has_recording": session["has_recording"],
            "scheduled_for": session["scheduled_for"],
        },
        headers=NO_STORE_HEADERS,
    )


@router.get("/sessions/{session_id}/report")
async def session_report(
    session_id: str, store: CallStore = Depends(get_store)
) -> JSONResponse:
    """Return safe public session details and Milestone 3 coaching report (H10)."""
    session = (
        await store.get_session_public(session_id)
        if SESSION_ID_PATTERN.fullmatch(session_id)
        else None
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    return JSONResponse(session, headers=NO_STORE_HEADERS)


def _parse_byte_range(range_header: str, total_size: int) -> tuple[int, int] | None:
    """Parse a single HTTP Range header (`bytes=start-end`) into inclusive byte bounds."""
    if not range_header.startswith("bytes="):
        return None
    spec = range_header[6:].split(",", 1)[0].strip()
    if "-" not in spec:
        return None
    start_str, end_str = spec.split("-", 1)
    if not start_str and not end_str:
        return None
    try:
        if not start_str:
            suffix = int(end_str)
            if suffix <= 0:
                return None
            return max(0, total_size - suffix), total_size - 1
        start = int(start_str)
        end = int(end_str) if end_str else total_size - 1
    except ValueError:
        return None
    if start < 0 or start >= total_size or end < start:
        return None
    return start, min(end, total_size - 1)


@router.get("/sessions/{session_id}/audio")
async def session_audio(
    session_id: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    store: CallStore = Depends(get_store),
) -> Response:
    """Stream exact byte range from private GCS with HTTP Range (206) support (H7)."""
    if not SESSION_ID_PATTERN.fullmatch(session_id):
        raise HTTPException(status_code=404, detail="Recording not found.")
    blob_name = await store.get_recording_blob(session_id)
    if not blob_name:
        raise HTTPException(status_code=404, detail="Recording not available.")

    total = await get_recording_size(settings.gcs_recordings_bucket, blob_name)
    if not total:
        raise HTTPException(status_code=404, detail="Recording not available.")

    range_header = request.headers.get("range", "").strip()
    base_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if range_header:
        parsed = _parse_byte_range(range_header, total)
        if parsed is None:
            raise HTTPException(
                status_code=416,
                detail="Requested range not satisfiable.",
                headers={"Content-Range": f"bytes */{total}"},
            )
        start, end = parsed
        chunk = await download_recording_range(
            settings.gcs_recordings_bucket, blob_name, start=start, end=end
        )
        if chunk is None:
            raise HTTPException(status_code=404, detail="Recording not available.")
        return Response(
            content=chunk,
            status_code=206,
            media_type="audio/wav",
            headers={
                **base_headers,
                "Content-Range": f"bytes {start}-{end}/{total}",
                "Content-Length": str(len(chunk)),
            },
        )

    wav_bytes = await download_recording_range(settings.gcs_recordings_bucket, blob_name)
    if not wav_bytes:
        raise HTTPException(status_code=404, detail="Recording not available.")
    return Response(
        content=wav_bytes,
        status_code=200,
        media_type="audio/wav",
        headers={**base_headers, "Content-Length": str(len(wav_bytes))},
    )


@router.delete("/sessions/{session_id}/audio")
async def delete_session_audio(
    session_id: str,
    settings: Settings = Depends(get_settings),
    store: CallStore = Depends(get_store),
) -> JSONResponse:
    """Hide recording, delete from GCS, and clear blob name only on confirmed delete (H2)."""
    if not SESSION_ID_PATTERN.fullmatch(session_id):
        raise HTTPException(status_code=404, detail="Session not found.")
    blob_name = await store.hide_recording(session_id)
    if not blob_name:
        return JSONResponse({"deleted": True}, headers=NO_STORE_HEADERS)
    if settings.gcs_recordings_bucket:
        deleted = await delete_recording(settings.gcs_recordings_bucket, blob_name)
        if not deleted:
            raise HTTPException(
                status_code=502,
                detail="Could not delete the recording right now. Please try again.",
            )
    await store.finalize_recording_delete(session_id)
    return JSONResponse({"deleted": True}, headers=NO_STORE_HEADERS)


SAFE_ORGANIZER_PATTERN = r"^[A-Za-z0-9 ,&'()-]+$"


class ScheduleCallRequest(BaseModel):
    request_id: UUID
    access_code: Annotated[str, _text(64, 1)]
    organizer_name: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=2,
            max_length=50,
            pattern=SAFE_ORGANIZER_PATTERN,
        ),
    ]
    first_name: Annotated[str, _text(30, 1)]
    last_name: Annotated[str, _text(30)] = ""
    role: Annotated[str, _text(100, 1)]
    round: Literal["recruiter", "technical", "bar_raiser"]
    difficulty: Literal["soft", "hard", "tough"]
    duration_seconds: Literal[90, 300] = 300
    topics: Annotated[str, _text(300)] = ""
    resume_text: Annotated[str, _text(MAX_RESUME_CHARS)] = ""
    phone: Annotated[str, _text(32, 1)]
    delay_seconds: Literal[0, 60, 120, 300, 900] = 0
    consent: Literal[True]

    @field_validator("organizer_name")
    @classmethod
    def _reject_phone_digits_in_organizer(cls, v: str) -> str:
        # R1 & S1: Prevent phone numbers or multi-sentence scam messages in organizer_name.
        if sum(c.isdigit() for c in v) > 3:
            raise ValueError("too many digits")
        if len(v.split()) > 5:
            raise ValueError("too many words")
        return v


HR_FIELD_MESSAGES = {
    **FIELD_MESSAGES,
    "access_code": "Enter the Hiring Manager access code.",
    "organizer_name": "Enter a company or recruiter name (2-50 letters, numbers, or basic punctuation).",
    "first_name": "Enter the associate's first name (up to 30 characters).",
    "last_name": "Keep last name to 30 characters.",
    "delay_seconds": "Choose a valid schedule delay (Now, 1, 2, 5, or 15 minutes).",
}


@router.post("/hr/schedule-call")
async def hr_schedule_call(
    request: Request,
    settings: Settings = Depends(get_settings),
    store: CallStore = Depends(get_store),
    dialer: Dialer = Depends(get_dialer),
    scheduler: CallScheduler = Depends(get_scheduler),
) -> JSONResponse:
    """Schedule a Hiring Manager screening call (0-15 min delay) through the atomic queue (P1-P6)."""
    if not settings.enable_outbound:
        raise HTTPException(status_code=403, detail=REFUSALS[ReserveOutcome.DISABLED][1])

    raw = await _read_limited_body(request)
    try:
        body = ScheduleCallRequest.model_validate(json.loads(raw))
    except ValidationError as exc:
        field = str(exc.errors()[0]["loc"][0]) if exc.errors()[0]["loc"] else ""
        detail = HR_FIELD_MESSAGES.get(field, "Check the associate details and try again.")
        raise HTTPException(status_code=422, detail=detail) from None
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid request.") from None

    phone = normalize_destination(body.phone, settings.allowed_regions)
    if phone is None or phone == settings.twilio_phone_number:
        regions = ", ".join(settings.allowed_regions)
        raise HTTPException(
            status_code=422,
            detail=f"Enter a full number starting with +. Countries we can call: {regions}.",
        )

    # Verify Hiring Manager access code with brute-force lockout (P6).
    auth_outcome = await store.verify_hr_access_code(
        visitor=_visitor(request), access_code=body.access_code
    )
    if auth_outcome in REFUSALS:
        code, detail = REFUSALS[auth_outcome]
        if auth_outcome is ReserveOutcome.DISABLED:
            detail = "Hiring Manager access code is not configured yet."
        raise HTTPException(status_code=code, detail=detail)

    # P6 & R3: Synchronously reserve scheduler capacity; if full, still return an existing duplicate request_id.
    if not scheduler.try_reserve_capacity():
        existing_sid = await store.get_session_by_request_id(str(body.request_id))
        if existing_sid:
            return JSONResponse({"session_id": existing_sid}, headers=NO_STORE_HEADERS)
        raise HTTPException(
            status_code=503,
            detail="The call scheduler is full (max 5 pending calls). Try again shortly.",
        )

    full_name = f"{body.first_name} {body.last_name}".strip()
    try:
        reservation = await store.schedule_call(
            phone_e164=phone,
            request_id=str(body.request_id),
            delay_seconds=body.delay_seconds,
            details=SessionDetails(
                candidate_name=full_name,
                role=body.role,
                round=body.round,
                difficulty=body.difficulty,
                max_call_seconds=body.duration_seconds,
                topics=body.topics,
                resume_text=body.resume_text,
                session_type="screening",
                organizer_name=body.organizer_name,
            ),
        )
    except Exception:
        scheduler.release_capacity()
        raise

    log_event("hr_schedule_reservation", outcome=reservation.outcome.value)
    if reservation.outcome in REFUSALS:
        scheduler.release_capacity()
        code, detail = REFUSALS[reservation.outcome]
        raise HTTPException(status_code=code, detail=detail)

    session_id = reservation.session_id
    assert session_id is not None
    if reservation.outcome is ReserveOutcome.DUPLICATE:
        scheduler.release_capacity()
        return JSONResponse({"session_id": session_id}, headers=NO_STORE_HEADERS)

    scheduler.enqueue(
        session_id=session_id,
        phone_e164=phone,
        delay_seconds=float(body.delay_seconds),
        store=store,
        dialer=dialer,
        capacity_already_reserved=True,
    )
    return JSONResponse({"session_id": session_id}, headers=NO_STORE_HEADERS)


@router.post("/hr/cancel-scheduled/{session_id}")
async def hr_cancel_scheduled(
    session_id: str,
    request: Request,
    store: CallStore = Depends(get_store),
    scheduler: CallScheduler = Depends(get_scheduler),
) -> JSONResponse:
    """Atomically cancel a pending scheduled screening call (requires HR access code, P1, P6)."""
    if not SESSION_ID_PATTERN.fullmatch(session_id):
        raise HTTPException(status_code=404, detail="Session not found.")
    access_code = request.headers.get("x-hr-access-code", "").strip()
    if not access_code:
        raise HTTPException(status_code=403, detail="Enter the Hiring Manager access code.")
    auth_outcome = await store.verify_hr_access_code(
        visitor=_visitor(request), access_code=access_code
    )
    if auth_outcome in REFUSALS:
        code, detail = REFUSALS[auth_outcome]
        if auth_outcome is ReserveOutcome.DISABLED:
            detail = "Hiring Manager access code is not configured yet."
        raise HTTPException(status_code=code, detail=detail)
    canceled = await store.cancel_scheduled(session_id)
    if not canceled:
        raise HTTPException(
            status_code=409,
            detail="This call is already dialing or finished and cannot be canceled.",
        )
    scheduler.cancel_task(session_id)
    return JSONResponse({"canceled": True}, headers=NO_STORE_HEADERS)
