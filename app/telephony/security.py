from typing import Mapping

from twilio.request_validator import RequestValidator


def validate_twilio_signature(
    url: str,
    params: Mapping[str, str],
    signature: str | None,
    auth_token: str,
) -> bool:
    """Verify Twilio X-Twilio-Signature against canonical PUBLIC_BASE_URL."""
    if not signature or not auth_token:
        return False
    validator = RequestValidator(auth_token)
    return bool(validator.validate(url, dict(params), signature))
