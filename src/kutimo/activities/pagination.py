from datetime import UTC, datetime, timedelta
from struct import Struct
from uuid import UUID

from kutimo.rpc.pagination import InvalidPageToken, decode_page_token, encode_page_token

_epoch = datetime(1970, 1, 1, tzinfo=UTC)
_microsecond = timedelta(microseconds=1)
_history_cursor = Struct("!q16s")


def history_token(
    owner: UUID, occurred_at: datetime, record_id: UUID, *, show_deleted: bool = False
) -> str:
    position = _history_cursor.pack(
        (occurred_at - _epoch) // _microsecond, record_id.bytes
    )
    return encode_page_token(_history_prefix(owner, show_deleted) + position)


def history_position(
    token: str, owner: UUID, *, show_deleted: bool = False
) -> tuple[datetime, UUID]:
    payload = decode_page_token(
        token, _history_prefix(owner, show_deleted), _history_cursor.size
    )
    micros, record_id = _history_cursor.unpack(payload)
    try:
        instant = _epoch + micros * _microsecond
    except OverflowError:
        raise InvalidPageToken(
            "Use a page token returned for the same list request."
        ) from None
    return instant, UUID(bytes=record_id)


def _history_prefix(owner: UUID, show_deleted: bool) -> bytes:
    return (b"D" if show_deleted else b"R") + owner.bytes


def template_token(category: UUID | None, template_id: UUID) -> str:
    return encode_page_token(_template_prefix(category) + template_id.bytes)


def template_position(token: str, category: UUID | None) -> UUID:
    return UUID(bytes=decode_page_token(token, _template_prefix(category), 16))


def _template_prefix(category: UUID | None) -> bytes:
    if category is None:
        return b"T\x00"
    return b"T\x01" + category.bytes
