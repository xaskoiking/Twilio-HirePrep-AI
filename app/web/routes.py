"""Practice page, "Call Me Now" and call status."""

import io
import ipaddress
import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, StringConstraints, ValidationError
from pypdf import PdfReader

from app.config import Settings, get_settings
from app.logging_utils import log_event
from app.storage.store import CallStore, ReserveOutcome, SessionDetails, get_store
from app.telephony.dialer import Dialer, DialRejected, get_dialer
from app.telephony.phone import normalize_destination
from app.telephony.routes import SESSION_ID_PATTERN

router = APIRouter()

STATIC_DIR = Path(__file__).parent / "static"
MAX_RESUME_CHARS = 8000
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB (B6)
MAX_PDF_PAGES = 5  # 5 pages (B6)
# 8,000 characters can take several bytes each once JSON-encoded.
MAX_BODY_BYTES = 128 * 1024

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


@router.post("/extract-resume")
async def extract_resume(file: UploadFile = File(...)) -> dict[str, object]:
    """Extract text from a PDF or TXT resume in memory (B6: <=2 MB, <=5 pages, <=8,000 chars)."""
    filename = (file.filename or "").lower()
    content_type = (file.content_type or "").lower()
    is_pdf = filename.endswith(".pdf") or content_type == "application/pdf"
    is_txt = filename.endswith(".txt") or content_type.startswith("text/plain")
    if not (is_pdf or is_txt):
        raise HTTPException(status_code=422, detail="Upload a PDF or TXT file.")

    # Stream in chunks so oversized files are aborted before filling RAM.
    buf = bytearray()
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Resume file must be 2 MB or smaller.")

    raw_bytes = bytes(buf)
    if is_txt:
        text = raw_bytes.decode("utf-8", errors="ignore").strip()
    else:
        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
        except Exception:
            raise HTTPException(status_code=422, detail="Could not read that PDF file.") from None
        if len(reader.pages) > MAX_PDF_PAGES:
            raise HTTPException(
                status_code=422,
                detail=f"Keep PDF resumes to {MAX_PDF_PAGES} pages or fewer.",
            )
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        text = "\n\n".join(p for p in pages if p).strip()

    if not text:
        raise HTTPException(status_code=422, detail="No readable text found in that file.")

    truncated = len(text) > MAX_RESUME_CHARS
    return {"text": text[:MAX_RESUME_CHARS], "truncated": truncated}


@router.get("/session-status/{session_id}")
async def session_status(session_id: str, store: CallStore = Depends(get_store)) -> dict[str, str]:
    status = (
        await store.get_status(session_id) if SESSION_ID_PATTERN.fullmatch(session_id) else None
    )
    if status is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"status": status}
