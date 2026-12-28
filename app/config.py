from dataclasses import dataclass
import os
from urllib.parse import urlparse

from app.logging_utils import log_event


def _fetch_gsm_secret(project_id: str, secret_name: str, version: str = "1") -> str:
    """Fetch a pinned secret version from Google Secret Manager via ADC."""
    from google.cloud import secretmanager

    client = secretmanager.SecretManagerServiceClient()
    name = f"projects/{project_id}/secrets/{secret_name}/versions/{version}"
    response = client.access_secret_version(request={"name": name})
    return response.payload.data.decode("utf-8").strip()


def _resolve_secret(env_name: str, project_id: str, version: str = "1") -> str:
    value = os.environ.get(env_name, "").strip()
    if value:
        return value
    if project_id:
        return _fetch_gsm_secret(project_id, env_name, version=version)
    return ""


@dataclass(frozen=True)
class Settings:
    gcp_project_id: str
    public_base_url: str
    gemini_api_key: str
    gemini_live_model: str
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_phone_number: str
    max_call_seconds: int = 300
    wrap_up_seconds: int = 270
    stream_token_ttl_seconds: int = 60
    max_concurrent_calls: int = 3
    enable_outbound: bool = False
    enable_twilio_signature_check: bool = True
    enable_ws_signature_check: bool = False
    store_backend: str = "memory"
    gcs_recordings_bucket: str = ""
    gemini_eval_model: str = "gemini-3.8-flash"
    allowed_regions: tuple[str, ...] = ("US",)

    @property
    def media_stream_ws_url(self) -> str:
        """Build canonical wss:// URL for Twilio Media Streams from PUBLIC_BASE_URL."""
        parsed = urlparse(self.public_base_url.rstrip("/"))
        scheme = "wss" if parsed.scheme == "https" else "ws"
        return f"{scheme}://{parsed.netloc}/media-stream"

    def canonical_http_url(self, path: str) -> str:
        """Build canonical https:// URL for Twilio signature validation behind Cloud Run proxy."""
        base = self.public_base_url.rstrip("/")
        suffix = path if path.startswith("/") else f"/{path}"
        return f"{base}{suffix}"

    def validate_required(self) -> None:
        """Fail fast at startup if required runtime secrets/config are missing (S6)."""
        missing: list[str] = []
        if not self.gemini_api_key:
            missing.append("GEMINI_API_KEY")
        if self.enable_twilio_signature_check and not self.twilio_auth_token:
            missing.append("TWILIO_AUTH_TOKEN")
        if self.store_backend not in ("memory", "firestore"):
            raise RuntimeError("STORE_BACKEND must be 'memory' or 'firestore'")
        if self.store_backend == "firestore" and not self.gcp_project_id:
            missing.append("GCP_PROJECT_ID")
        if self.enable_outbound:
            for name, value in (
                ("TWILIO_ACCOUNT_SID", self.twilio_account_sid),
                ("TWILIO_PHONE_NUMBER", self.twilio_phone_number),
            ):
                if not value:
                    missing.append(name)
        if missing:
            raise RuntimeError(f"Missing required configuration: {', '.join(missing)}")
        if self.enable_outbound:
            # Calls cost money and reach real people, so limits must survive restarts and
            # webhooks must be verified.
            if self.store_backend != "firestore":
                raise RuntimeError("ENABLE_OUTBOUND requires STORE_BACKEND=firestore")
            if not (self.enable_twilio_signature_check and self.enable_ws_signature_check):
                raise RuntimeError("ENABLE_OUTBOUND requires both Twilio signature checks")
            if not self.public_base_url.startswith("https://"):
                raise RuntimeError("ENABLE_OUTBOUND requires an https PUBLIC_BASE_URL")


_cached_settings: Settings | None = None


def clear_settings_cache() -> None:
    global _cached_settings
    _cached_settings = None


def get_settings() -> Settings:
    """Load settings once on success; never cache failed GSM lookups (S6)."""
    global _cached_settings
    if _cached_settings is not None:
        return _cached_settings

    project_id = os.environ.get("GCP_PROJECT_ID", "").strip()
    secret_version = os.environ.get("GSM_SECRET_VERSION", "1").strip() or "1"
    enable_outbound = os.environ.get("ENABLE_OUTBOUND", "false").lower() == "true"

    try:
        settings = Settings(
            gcp_project_id=project_id,
            public_base_url=os.environ.get("PUBLIC_BASE_URL", "http://localhost:8080").strip(),
            gemini_api_key=_resolve_secret("GEMINI_API_KEY", project_id, secret_version),
            gemini_live_model=os.environ.get("GEMINI_LIVE_MODEL", "gemini-live-1").strip(),
            twilio_account_sid=_resolve_secret("TWILIO_ACCOUNT_SID", project_id, secret_version),
            twilio_auth_token=_resolve_secret("TWILIO_AUTH_TOKEN", project_id, secret_version),
            twilio_phone_number=_resolve_secret("TWILIO_PHONE_NUMBER", project_id, secret_version),
            max_call_seconds=int(os.environ.get("MAX_CALL_SECONDS", "300")),
            wrap_up_seconds=int(os.environ.get("WRAP_UP_SECONDS", "270")),
            stream_token_ttl_seconds=int(os.environ.get("STREAM_TOKEN_TTL_SECONDS", "60")),
            max_concurrent_calls=int(os.environ.get("MAX_CONCURRENT_CALLS", "3")),
            enable_outbound=enable_outbound,
            enable_twilio_signature_check=os.environ.get(
                "ENABLE_TWILIO_SIGNATURE_CHECK", "true"
            ).lower()
            == "true",
            enable_ws_signature_check=os.environ.get("ENABLE_WS_SIGNATURE_CHECK", "false").lower()
            == "true",
            store_backend=os.environ.get("STORE_BACKEND", "memory").strip().lower(),
            gcs_recordings_bucket=os.environ.get("GCS_RECORDINGS_BUCKET", "").strip(),
            gemini_eval_model=os.environ.get("GEMINI_EVAL_MODEL", "gemini-3.8-flash").strip(),
            allowed_regions=tuple(
                r.strip().upper()
                for r in os.environ.get("ALLOWED_REGIONS", "US").split(",")
                if r.strip()
            ),
        )
    except Exception as exc:
        log_event("settings_load_failed", severity="ERROR", error_type=type(exc).__name__)
        raise

    _cached_settings = settings
    return settings
