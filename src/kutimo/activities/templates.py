from dataclasses import dataclass
from uuid import UUID, uuid4

from pydantic import TypeAdapter
from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    Table,
    Text,
    Uuid,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql.elements import ColumnElement

from kutimo.activities.fields import ActivityFields
from kutimo.catalogue.template_status import TemplateStatus as TemplateStatus

metadata = MetaData()
templates = Table(
    "activity_templates",
    metadata,
    Column("id", Uuid, primary_key=True),
)
versions = Table(
    "activity_template_versions",
    metadata,
    Column("template_id", Uuid, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("status", Text, nullable=False),
    Column("category_id", Uuid, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("description", Text, nullable=False),
    Column("fields", JSONB, nullable=False),
)

fields_adapter = TypeAdapter(ActivityFields)


@dataclass(frozen=True, slots=True)
class ActivityTemplateDetails:
    category_id: UUID
    display_name: str
    description: str
    fields: ActivityFields


@dataclass(frozen=True, slots=True)
class ActivityTemplateVersion:
    template_id: UUID
    version: int
    status: TemplateStatus
    details: ActivityTemplateDetails


class ActivityTemplateRepository:
    """Store activity template versions in a caller-managed transaction."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def create(self, details: ActivityTemplateDetails) -> ActivityTemplateVersion:
        template_id = uuid4()
        await self._connection.execute(insert(templates).values(id=template_id))
        return await self._insert_draft(template_id, 1, details)

    async def create_replacement(
        self, template_id: UUID, details: ActivityTemplateDetails
    ) -> ActivityTemplateVersion | None:
        if not await self._lock(template_id):
            return None
        if await self._get_by_status(template_id, TemplateStatus.DRAFT) is not None:
            return None
        result = await self._connection.execute(
            select(func.max(versions.c.version)).where(
                versions.c.template_id == template_id
            )
        )
        latest: int = result.scalar_one()
        return await self._insert_draft(template_id, latest + 1, details)

    async def update_draft(
        self, template_id: UUID, version: int, details: ActivityTemplateDetails
    ) -> bool:
        if not await self._lock(template_id):
            return False
        result = await self._connection.execute(
            update(versions)
            .where(
                versions.c.template_id == template_id,
                versions.c.version == version,
                versions.c.status == TemplateStatus.DRAFT,
            )
            .values(**self._details_values(details))
            .returning(versions.c.version)
        )
        return result.scalar_one_or_none() is not None

    async def publish(self, template_id: UUID, version: int) -> bool:
        if not await self._lock(template_id):
            return False
        draft = await self._get_by_status(template_id, TemplateStatus.DRAFT)
        if draft is None or draft.version != version:
            return False
        await self._connection.execute(
            update(versions)
            .where(
                versions.c.template_id == template_id,
                versions.c.status == TemplateStatus.PUBLISHED,
            )
            .values(status=TemplateStatus.ARCHIVED)
        )
        return await self._set_status(
            template_id, version, TemplateStatus.DRAFT, TemplateStatus.PUBLISHED
        )

    async def archive(self, template_id: UUID, version: int) -> bool:
        if not await self._lock(template_id):
            return False
        return await self._set_status(
            template_id, version, TemplateStatus.PUBLISHED, TemplateStatus.ARCHIVED
        )

    async def get(
        self, template_id: UUID, version: int
    ) -> ActivityTemplateVersion | None:
        return await self._get(template_id, versions.c.version == version)

    async def list_versions(self, template_id: UUID) -> list[ActivityTemplateVersion]:
        result = await self._connection.execute(
            select(versions)
            .where(versions.c.template_id == template_id)
            .order_by(versions.c.version)
        )
        return [self._from_row(row) for row in result.mappings()]

    async def get_for_update(
        self, template_id: UUID, version: int
    ) -> ActivityTemplateVersion | None:
        if not await self._lock(template_id):
            return None
        return await self.get(template_id, version)

    async def get_published(
        self, template_id: UUID, *, lock_for_share: bool = False
    ) -> ActivityTemplateVersion | None:
        return await self._get(
            template_id,
            versions.c.status == TemplateStatus.PUBLISHED,
            lock_for_share=lock_for_share,
        )

    async def list_published(
        self, *, limit: int, after: UUID | None = None, category_id: UUID | None = None
    ) -> list[ActivityTemplateVersion]:
        if limit < 1:
            raise ValueError("Activity template page size must be positive")
        query = select(versions).where(versions.c.status == TemplateStatus.PUBLISHED)
        if category_id is not None:
            query = query.where(versions.c.category_id == category_id)
        if after is not None:
            query = query.where(versions.c.template_id > after)
        result = await self._connection.execute(
            query.order_by(versions.c.template_id).limit(limit)
        )
        return [self._from_row(row) for row in result.mappings()]

    async def get_published_for_recording(
        self, template_id: UUID, version: int
    ) -> ActivityTemplateVersion | None:
        return await self._get(
            template_id,
            (versions.c.version == version)
            & (versions.c.status == TemplateStatus.PUBLISHED),
            lock_for_share=True,
        )

    async def _get_by_status(
        self, template_id: UUID, status: TemplateStatus
    ) -> ActivityTemplateVersion | None:
        return await self._get(template_id, versions.c.status == status)

    async def _lock(self, template_id: UUID) -> bool:
        result = await self._connection.execute(
            select(templates.c.id)
            .where(templates.c.id == template_id)
            .with_for_update()
        )
        return result.scalar_one_or_none() is not None

    async def _insert_draft(
        self, template_id: UUID, version: int, details: ActivityTemplateDetails
    ) -> ActivityTemplateVersion:
        await self._connection.execute(
            insert(versions).values(
                template_id=template_id,
                version=version,
                status=TemplateStatus.DRAFT,
                **self._details_values(details),
            )
        )
        return ActivityTemplateVersion(
            template_id, version, TemplateStatus.DRAFT, details
        )

    @staticmethod
    def _details_values(details: ActivityTemplateDetails) -> dict[str, object]:
        return {
            "category_id": details.category_id,
            "display_name": details.display_name,
            "description": details.description,
            "fields": fields_adapter.dump_python(details.fields, mode="json"),
        }

    async def _set_status(
        self,
        template_id: UUID,
        version: int,
        previous: TemplateStatus,
        target: TemplateStatus,
    ) -> bool:
        result = await self._connection.execute(
            update(versions)
            .where(
                versions.c.template_id == template_id,
                versions.c.version == version,
                versions.c.status == previous,
            )
            .values(status=target)
            .returning(versions.c.version)
        )
        return result.scalar_one_or_none() is not None

    async def _get(
        self,
        template_id: UUID,
        predicate: ColumnElement[bool],
        *,
        lock_for_share: bool = False,
    ) -> ActivityTemplateVersion | None:
        query = select(versions).where(versions.c.template_id == template_id, predicate)
        if lock_for_share:
            # Leave concurrent recordings unblocked while preventing archival.
            query = query.with_for_update(read=True)
        result = await self._connection.execute(query)
        row = result.mappings().one_or_none()
        return self._from_row(row) if row is not None else None

    @staticmethod
    def _from_row(row: RowMapping) -> ActivityTemplateVersion:
        return ActivityTemplateVersion(
            row["template_id"],
            row["version"],
            TemplateStatus(row["status"]),
            ActivityTemplateDetails(
                row["category_id"],
                row["display_name"],
                row["description"],
                fields_adapter.validate_python(row["fields"]),
            ),
        )
