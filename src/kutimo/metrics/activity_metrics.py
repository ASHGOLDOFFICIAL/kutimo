from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    Column,
    MetaData,
    Numeric,
    Table,
    Text,
    Uuid,
    case,
    cast,
    func,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kutimo.activities.fields import FieldType
from kutimo.activities.record_storage import records
from kutimo.activities.templates import ActivityTemplateRepository
from kutimo.metrics.outbox import MetricIdentity, record_snapshot

APPLICATION_ID = "kutimo"
_TEMPLATE_LOCK = 72301
_OWNER_LOCK = 72302
_NUMERIC_TYPES = (FieldType.INTEGER, FieldType.FLOAT)

definitions = Table(
    "metric_definitions",
    MetaData(),
    Column("id", Uuid, primary_key=True),
    Column("metric_key", Text, nullable=False),
    Column("template_id", Uuid, nullable=False),
    Column("aggregation", Text, nullable=False),
    Column("field_key", Text),
    Column("unit", Text),
    Column("backfill_after_owner", Text),
    Column("backfill_complete", Boolean, nullable=False),
)


class MetricAggregation(StrEnum):
    COUNT = "count"
    SUM = "sum"


@dataclass(frozen=True, slots=True)
class ActivityMetric:
    id: UUID
    key: str
    template_id: UUID
    aggregation: MetricAggregation
    field_key: str | None
    unit: str | None
    backfill_complete: bool = False


class MetricTemplateUnavailable(ValueError):
    """The template does not have a published version."""


def _definition(row: RowMapping) -> ActivityMetric:
    return ActivityMetric(
        row["id"],
        row["metric_key"],
        row["template_id"],
        MetricAggregation(row["aggregation"]),
        row["field_key"],
        row["unit"],
        row["backfill_complete"],
    )


class MetricDefinitions:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def create(
        self,
        key: str,
        template_id: UUID,
        aggregation: MetricAggregation,
        field_key: str | None,
    ) -> ActivityMetric | None:
        if not key.strip() or len(key) > 256 or "\x00" in key:
            raise ValueError("Metric key must be nonblank and at most 256 characters.")
        if aggregation == MetricAggregation.COUNT and field_key is not None:
            raise ValueError("A count metric does not take a field key.")

        # No source mutation can miss a definition while its backfill is being scheduled.
        await self._connection.execute(
            select(
                func.pg_advisory_xact_lock(
                    _TEMPLATE_LOCK, func.hashtext(str(template_id))
                )
            )
        )
        template = await ActivityTemplateRepository(self._connection).get_published(
            template_id
        )
        if template is None:
            raise MetricTemplateUnavailable
        unit = None
        if aggregation == MetricAggregation.SUM:
            field = next(
                (f for f in template.details.fields.fields if f.key == field_key), None
            )
            if field is None or field.field_type not in _NUMERIC_TYPES:
                raise ValueError(
                    "A sum metric needs a numeric field on the published template."
                )
            unit = field.unit

        result = await self._connection.execute(
            insert(definitions)
            .values(
                id=uuid4(),
                metric_key=key,
                template_id=template_id,
                aggregation=aggregation,
                field_key=field_key,
                unit=unit,
            )
            .on_conflict_do_nothing(index_elements=[definitions.c.metric_key])
            .returning(definitions)
        )
        row = result.mappings().one_or_none()
        return _definition(row) if row is not None else None

    async def get(self, definition_id: UUID) -> ActivityMetric | None:
        result = await self._connection.execute(
            select(definitions).where(definitions.c.id == definition_id)
        )
        row = result.mappings().one_or_none()
        return _definition(row) if row is not None else None

    async def list(self, after: UUID | None, limit: int) -> list[ActivityMetric]:
        query = select(definitions).order_by(definitions.c.id).limit(limit)
        if after is not None:
            query = query.where(definitions.c.id > after)
        result = await self._connection.execute(query)
        return [_definition(row) for row in result.mappings()]


async def _lock_owner(
    connection: AsyncConnection, owner: str, template_id: UUID
) -> None:
    await connection.execute(
        select(
            func.pg_advisory_xact_lock(
                _OWNER_LOCK, func.hashtext(f"{template_id}/{owner}")
            )
        )
    )


async def lock_activity_source(
    connection: AsyncConnection, owner: str, template_id: UUID
) -> None:
    await connection.execute(
        select(
            func.pg_advisory_xact_lock_shared(
                _TEMPLATE_LOCK, func.hashtext(str(template_id))
            )
        )
    )
    await _lock_owner(connection, owner, template_id)


async def refresh_activity_metrics(
    connection: AsyncConnection, owner: str, template_id: UUID
) -> None:
    """Recalculate after changing source data, with the source lock held."""
    result = await connection.execute(
        select(definitions).where(definitions.c.template_id == template_id)
    )
    for row in result.mappings():
        await _refresh(connection, owner, _definition(row))


async def _refresh(
    connection: AsyncConnection, owner: str, metric: ActivityMetric
) -> None:
    try:
        user_id = UUID(owner)
    except ValueError:
        # Imported records without an Autentigo user identity cannot be published.
        return

    filters = (
        records.c.owner_id == owner,
        records.c.template_id == metric.template_id,
        records.c.deleted_at.is_(None),
    )
    if metric.aggregation == MetricAggregation.COUNT:
        count: int = (
            await connection.execute(select(func.count()).where(*filters))
        ).scalar_one()
        value = Decimal(count)
    else:
        versions = await ActivityTemplateRepository(connection).list_versions(
            metric.template_id
        )
        compatible = [
            version.version
            for version in versions
            if any(
                field.key == metric.field_key
                and field.unit == metric.unit
                and field.field_type in _NUMERIC_TYPES
                for field in version.details.fields.fields
            )
        ]
        field_value = func.jsonb_extract_path(records.c["values"], metric.field_key)
        numeric = case(
            (
                func.jsonb_typeof(field_value) == "number",
                cast(
                    func.jsonb_extract_path_text(records.c["values"], metric.field_key),
                    Numeric(),
                ),
            ),
            else_=None,
        )
        value = (
            await connection.execute(
                select(func.coalesce(func.sum(numeric), Decimal(0))).where(
                    *filters, records.c.template_version.in_(compatible)
                )
            )
        ).scalar_one()
    await record_snapshot(
        connection, MetricIdentity(APPLICATION_ID, user_id, metric.key), value
    )


async def backfill_next(engine: AsyncEngine) -> bool:
    """Advance one definition by one owner in a transaction that can be retried."""
    async with engine.begin() as connection:
        pending = await connection.execute(
            select(definitions)
            .where(definitions.c.backfill_complete.is_(False))
            .order_by(definitions.c.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        row = pending.mappings().one_or_none()
        if row is None:
            return False
        metric = _definition(row)
        query = (
            select(records.c.owner_id)
            .where(
                records.c.template_id == metric.template_id,
                records.c.deleted_at.is_(None),
            )
            .order_by(records.c.owner_id)
            .limit(1)
        )
        after: str | None = row["backfill_after_owner"]
        if after is not None:
            query = query.where(records.c.owner_id > after)
        owner: str | None = (await connection.execute(query)).scalar_one_or_none()
        job = update(definitions).where(definitions.c.id == metric.id)
        if owner is None:
            await connection.execute(job.values(backfill_complete=True))
        else:
            await _lock_owner(connection, owner, metric.template_id)
            await _refresh(connection, owner, metric)
            await connection.execute(job.values(backfill_after_owner=owner))
        return True
