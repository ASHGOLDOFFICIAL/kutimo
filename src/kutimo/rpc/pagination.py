from base64 import b64decode, urlsafe_b64encode
from binascii import Error


class InvalidPageToken(ValueError):
    pass


def page_size(requested: int) -> int:
    if requested < 0:
        raise ValueError("Page size must be nonnegative.")
    return min(requested or 50, 100)


def encode_page_token(value: bytes) -> str:
    return urlsafe_b64encode(value).decode("ascii").rstrip("=")


def decode_page_token(token: str, prefix: bytes, length: int) -> bytes:
    error_message = "Use a page token returned for the same list request."
    if len(token) > 4 * ((len(prefix) + length + 2) // 3):
        raise InvalidPageToken(error_message)
    try:
        raw = b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
    except (ValueError, Error):
        raise InvalidPageToken(error_message) from None
    if len(raw) != len(prefix) + length or not raw.startswith(prefix):
        raise InvalidPageToken(error_message)
    return raw[len(prefix) :]
