import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol, cast
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    MetaData,
    Table,
    Text,
    Uuid,
    delete,
    insert,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

snapshots = Table(
    "metric_snapshots",
    MetaData(),
    Column("application_id", Text, primary_key=True),
    Column("user_id", Uuid, primary_key=True),
    Column("metric_key", Text, primary_key=True),
    Column("value", Text, nullable=False),
    Column("version", BigInteger, nullable=False),
)

outbox = Table(
    "metric_outbox",
    MetaData(),
    Column("event_id", Uuid, primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("payload", Text, nullable=False),
)


@dataclass(frozen=True, slots=True)
class MetricIdentity:
    application_id: str
    user_id: UUID
    metric_key: str

    def __post_init__(self) -> None:
        for key, limit in ((self.application_id, 128), (self.metric_key, 256)):
            if not key.strip() or len(key) > limit or "\x00" in key:
                raise ValueError("Invalid Premio metric identity")


def decimal_string(value: Decimal) -> str:
    if not value.is_finite():
        raise ValueError("Metric value must be finite")
    if value.is_zero():
        return "0"
    if not -16383 <= value.adjusted() < 131072:
        raise ValueError("Metric value exceeds Premio's precision")
    whole, dot, fraction = format(value, "f").partition(".")
    fraction = fraction.rstrip("0")
    if len(fraction) > 16383:
        raise ValueError("Metric value exceeds Premio's precision")
    return whole + dot + fraction if fraction else whole


async def record_snapshot(
    connection: AsyncConnection, identity: MetricIdentity, value: Decimal
) -> int | None:
    """Store a changed value and its event inside the caller's transaction.

    Serialize source calculation and recording for the same identity before reading
    the source data. The upsert serializes version assignment, not calculation.
    """
    serialized = decimal_string(value)
    statement = pg_insert(snapshots).values(
        application_id=identity.application_id,
        user_id=identity.user_id,
        metric_key=identity.metric_key,
        value=serialized,
        version=1,
    )
    result = await connection.execute(
        statement.on_conflict_do_update(
            index_elements=[
                snapshots.c.application_id,
                snapshots.c.user_id,
                snapshots.c.metric_key,
            ],
            set_={
                "value": statement.excluded.value,
                "version": snapshots.c.version + 1,
            },
            where=snapshots.c.value != statement.excluded.value,
        ).returning(snapshots.c.version)
    )
    version = cast(int | None, result.scalar_one_or_none())
    if version is None:
        return None

    event_id = uuid4()
    occurred_at = datetime.now(UTC)
    payload = json.dumps(
        {
            "eventId": str(event_id),
            "schemaVersion": 1,
            "applicationId": identity.application_id,
            "userId": str(identity.user_id),
            "metricKey": identity.metric_key,
            "value": serialized,
            "version": version,
            "occurredAt": occurred_at.isoformat(),
        },
        separators=(",", ":"),
    )
    await connection.execute(
        insert(outbox).values(
            event_id=event_id, created_at=occurred_at, payload=payload
        )
    )
    return version


class MetricPublisher(Protocol):
    async def publish(self, event_id: UUID, payload: bytes) -> None:
        """Return only after RabbitMQ confirms the message was routed."""


async def publish_next(engine: AsyncEngine, publisher: MetricPublisher) -> bool:
    async with engine.begin() as connection:
        result = await connection.execute(
            select(outbox.c.event_id, outbox.c.payload)
            .order_by(outbox.c.created_at, outbox.c.event_id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        row = result.one_or_none()
        if row is None:
            return False
        event_id = cast(UUID, row.event_id)
        await publisher.publish(event_id, cast(str, row.payload).encode())
        await connection.execute(delete(outbox).where(outbox.c.event_id == event_id))
        return True
