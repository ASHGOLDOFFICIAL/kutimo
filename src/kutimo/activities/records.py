from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Column,
    DateTime,
    Integer,
    MetaData,
    Table,
    Text,
    Uuid,
    func,
    insert,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql.elements import ColumnElement

from kutimo.activities.templates import ActivityTemplateRepository

type ActivityValue = int | float | str | bool

records = Table(
    "activity_records",
    MetaData(),
    Column("id", Uuid, primary_key=True),
    Column("owner_id", Text, nullable=False),
    Column("template_id", Uuid, nullable=False),
    Column("template_version", Integer, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("values", JSONB, nullable=False),
    Column("deleted_at", DateTime(timezone=True)),
)


class ActivityTemplateUnavailable(ValueError):
    """The requested template version is unavailable for new records."""


@dataclass(frozen=True, slots=True)
class ActivityEntry:
    template_id: UUID
    template_version: int
    occurred_at: datetime
    values: Mapping[str, ActivityValue]

    def __post_init__(self) -> None:
        if self.occurred_at.utcoffset() is None:
            raise ValueError("Activity occurrence time must include a UTC offset")


@dataclass(frozen=True, slots=True)
class ActivityRecord:
    id: UUID
    owner_id: str
    entry: ActivityEntry
    deleted_at: datetime | None = None


class ActivityRepository:
    """Manage user activities within a caller-managed transaction."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection
        self._templates = ActivityTemplateRepository(connection)

    async def create(self, owner_id: str, entry: ActivityEntry) -> ActivityRecord:
        if not owner_id.strip():
            raise ValueError("Activity owner must be nonblank")
        template = await self._templates.get_published_for_recording(
            entry.template_id, entry.template_version
        )
        if template is None:
            raise ActivityTemplateUnavailable(
                "Activity template version is unavailable"
            )
        values = dict(entry.values)
        template.details.fields.validate(values)
        record_id = uuid4()
        await self._connection.execute(
            insert(records).values(
                id=record_id,
                owner_id=owner_id,
                template_id=entry.template_id,
                template_version=entry.template_version,
                occurred_at=entry.occurred_at,
                values=values,
            )
        )
        return ActivityRecord(
            record_id,
            owner_id,
            ActivityEntry(
                entry.template_id, entry.template_version, entry.occurred_at, values
            ),
        )

    async def get(
        self, owner_id: str, record_id: UUID, *, show_deleted: bool = False
    ) -> ActivityRecord | None:
        query = select(records).where(
            records.c.owner_id == owner_id, records.c.id == record_id
        )
        if not show_deleted:
            query = query.where(records.c.deleted_at.is_(None))
        result = await self._connection.execute(query)
        row = result.mappings().one_or_none()
        return self._from_row(row) if row is not None else None

    async def list(
        self,
        owner_id: str,
        *,
        limit: int,
        before: tuple[datetime, UUID] | None = None,
        show_deleted: bool = False,
        template_id: UUID | None = None,
        template_versions: Collection[int] | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[ActivityRecord]:
        """List an owner's records with optional inclusive start and exclusive end."""
        if limit < 1:
            raise ValueError("Activity page size must be positive")
        if any(
            bound is not None and bound.utcoffset() is None for bound in (start, end)
        ):
            raise ValueError("Window bounds must include a UTC offset")
        if (
            start is not None
            and end is not None
            and start.astimezone(UTC) >= end.astimezone(UTC)
        ):
            raise ValueError("Window end must be after its start")
        query = select(records).where(records.c.owner_id == owner_id)
        if not show_deleted:
            query = query.where(records.c.deleted_at.is_(None))
        if template_id is not None:
            query = query.where(records.c.template_id == template_id)
        if template_versions is not None:
            if template_id is None:
                raise ValueError(
                    "Specify the activity template when filtering by version"
                )
            query = query.where(records.c.template_version.in_(template_versions))
        if start is not None:
            query = query.where(records.c.occurred_at >= start)
        if end is not None:
            query = query.where(records.c.occurred_at < end)
        if before is not None:
            query = query.where(
                tuple_(records.c.occurred_at, records.c.id) < tuple_(*before)
            )
        result = await self._connection.execute(
            query.order_by(records.c.occurred_at.desc(), records.c.id.desc()).limit(
                limit
            )
        )
        return [self._from_row(row) for row in result.mappings()]

    async def update(
        self,
        owner_id: str,
        record_id: UUID,
        *,
        occurred_at: datetime | None = None,
        values: Mapping[str, ActivityValue] | None = None,
    ) -> ActivityRecord | None:
        result = await self._connection.execute(
            select(records)
            .where(self._owned_active_record(owner_id, record_id))
            .with_for_update()
        )
        row = result.mappings().one_or_none()
        if row is None:
            return None
        record = self._from_row(row)
        entry = replace(
            record.entry,
            occurred_at=occurred_at
            if occurred_at is not None
            else record.entry.occurred_at,
            values=dict(values) if values is not None else record.entry.values,
        )
        template = await self._templates.get(entry.template_id, entry.template_version)
        if template is None:
            raise RuntimeError("Activity references a missing template version")
        template.details.fields.validate(entry.values)
        result = await self._connection.execute(
            update(records)
            .where(self._owned_active_record(owner_id, record_id))
            .values(occurred_at=entry.occurred_at, values=dict(entry.values))
            .returning(records.c.id)
        )
        if result.scalar_one_or_none() is None:
            return None
        return replace(record, entry=entry)

    async def delete(self, owner_id: str, record_id: UUID) -> ActivityRecord | None:
        result = await self._connection.execute(
            update(records)
            .where(self._owned_active_record(owner_id, record_id))
            .values(deleted_at=func.now())
            .returning(records)
        )
        row = result.mappings().one_or_none()
        return self._from_row(row) if row is not None else None

    @staticmethod
    def _owned_active_record(owner_id: str, record_id: UUID) -> ColumnElement[bool]:
        return (
            (records.c.owner_id == owner_id)
            & (records.c.id == record_id)
            & records.c.deleted_at.is_(None)
        )

    @staticmethod
    def _from_row(row: RowMapping) -> ActivityRecord:
        return ActivityRecord(
            row["id"],
            row["owner_id"],
            ActivityEntry(
                row["template_id"],
                row["template_version"],
                row["occurred_at"],
                row["values"],
            ),
            deleted_at=row["deleted_at"],
        )
