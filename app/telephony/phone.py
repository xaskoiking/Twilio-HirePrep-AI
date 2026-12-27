"""Destination checks before dialing (B3)."""

import phonenumbers
from phonenumbers import PhoneNumberType

_DIALABLE_TYPES = {
    PhoneNumberType.FIXED_LINE,
    PhoneNumberType.MOBILE,
    PhoneNumberType.FIXED_LINE_OR_MOBILE,
    PhoneNumberType.VOIP,
}


def normalize_destination(raw: str, allowed_regions: tuple[str, ...]) -> str | None:
    """Return the E.164 number, or None if we must not call it.

    Checks the number's real country: +1 also covers Canada and Caribbean countries.
    """
    if not raw.strip().startswith("+"):
        return None
    try:
        number = phonenumbers.parse(raw, None)
    except phonenumbers.NumberParseException:
        return None
    if number.extension or not phonenumbers.is_valid_number(number):
        return None
    if phonenumbers.region_code_for_number(number) not in allowed_regions:
        return None
    if phonenumbers.number_type(number) not in _DIALABLE_TYPES:
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
