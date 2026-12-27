from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.logging_utils import log_event
from app.telephony.media_stream import router as media_stream_router
from app.telephony.routes import router as telephony_router
from app.web.routes import STATIC_DIR, router as web_router


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # S6: Fail fast on startup if required secrets/config are missing.
    settings = get_settings()
    settings.validate_required()
    log_event(
        "app_started",
        gemini_model=settings.gemini_live_model,
        max_concurrent_calls=settings.max_concurrent_calls,
        ws_sig_enforced=settings.enable_ws_signature_check,
        store_backend=settings.store_backend,
        outbound_enabled=settings.enable_outbound,
    )
    yield


app = FastAPI(
    title="Twilio HirePrep AI",
    description="Real-time voice interview practice coach powered by Twilio Media Streams and Gemini Live.",
    version="0.2.0",
    lifespan=lifespan,
    # B11: no public API documentation.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.include_router(telephony_router)
app.include_router(media_stream_router)
app.include_router(web_router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# S3: Use /health instead of /healthz (Cloud Run reserves *z paths).
@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
