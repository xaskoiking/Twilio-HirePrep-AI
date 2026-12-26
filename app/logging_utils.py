import json
import sys
from datetime import datetime, timezone
from typing import Any


def log_event(event: str, severity: str = "INFO", call_id: str | None = None, **fields: Any) -> None:
    """Emit structured JSON telemetry to stdout for Cloud Logging.

    Never pass raw exception strings, transcripts, resumes, secrets, or phone numbers.
    """
    payload: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "severity": severity,
        "event": event,
    }
    if call_id is not None:
        payload["call_id"] = call_id
    payload.update(fields)
    sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stdout.flush()
