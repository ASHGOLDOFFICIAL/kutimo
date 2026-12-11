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

from kutimo.activities.templates import ActivityTemplateRepository
from kutimo.catalogue.template_status import TemplateStatus
from kutimo.habits.rules import HabitRule

_metadata = MetaData()
_templates = Table(
    "habit_templates",
    _metadata,
    Column("id", Uuid, primary_key=True),
)
_versions = Table(
    "habit_template_versions",
    _metadata,
    Column("template_id", Uuid, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("status", Text, nullable=False),
    Column("category_id", Uuid, nullable=False),
    Column("activity_template_id", Uuid, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("description", Text, nullable=False),
    Column("rule", JSONB, nullable=False),
)
_rule_adapter = TypeAdapter(HabitRule)


@dataclass(frozen=True, slots=True)
class HabitTemplateDetails:
    category_id: UUID
    activity_template_id: UUID
    display_name: str
    description: str
    rule: HabitRule

    def __post_init__(self) -> None:
        if not self.display_name.strip():
            raise ValueError("A habit template display name is required")


@dataclass(frozen=True, slots=True)
class HabitTemplateVersion:
    template_id: UUID
    version: int
    status: TemplateStatus
    details: HabitTemplateDetails


class HabitTemplateRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def create(self, details: HabitTemplateDetails) -> HabitTemplateVersion:
        template_id = uuid4()
        await self._connection.execute(insert(_templates).values(id=template_id))
        return await self._insert_draft(template_id, 1, details)

    async def create_replacement(
        self, template_id: UUID, details: HabitTemplateDetails
    ) -> HabitTemplateVersion | None:
        if not await self._lock(template_id):
            return None
        if await self._get(template_id, _versions.c.status == TemplateStatus.DRAFT):
            return None
        result = await self._connection.execute(
            select(func.max(_versions.c.version)).where(
                _versions.c.template_id == template_id
            )
        )
        latest: int = result.scalar_one()
        return await self._insert_draft(template_id, latest + 1, details)

    async def update_draft(
        self, template_id: UUID, version: int, details: HabitTemplateDetails
    ) -> bool:
        if not await self._lock(template_id):
            return False
        result = await self._connection.execute(
            update(_versions)
            .where(
                _versions.c.template_id == template_id,
                _versions.c.version == version,
                _versions.c.status == TemplateStatus.DRAFT,
            )
            .values(**_details_values(details))
            .returning(_versions.c.version)
        )
        return result.scalar_one_or_none() is not None

    async def publish(self, template_id: UUID, version: int) -> bool:
        if not await self._lock(template_id):
            return False
        draft = await self.get(template_id, version)
        if draft is None or draft.status != TemplateStatus.DRAFT:
            return False
        activity = await ActivityTemplateRepository(self._connection).get_published(
            draft.details.activity_template_id, lock_for_share=True
        )
        if activity is None:
            raise ValueError(
                "Publish the referenced activity template before the habit template"
            )
        rule = draft.details.rule.bind_activity_units(activity.details.fields)
        await self._connection.execute(
            update(_versions)
            .where(
                _versions.c.template_id == template_id,
                _versions.c.version == version,
                _versions.c.status == TemplateStatus.DRAFT,
            )
            .values(rule=_rule_adapter.dump_python(rule, mode="json"))
        )
        await self._connection.execute(
            update(_versions)
            .where(
                _versions.c.template_id == template_id,
                _versions.c.status == TemplateStatus.PUBLISHED,
            )
            .values(status=TemplateStatus.ARCHIVED)
        )
        return await self._transition(
            template_id, version, TemplateStatus.DRAFT, TemplateStatus.PUBLISHED
        )

    async def archive(self, template_id: UUID, version: int) -> bool:
        if not await self._lock(template_id):
            return False
        return await self._transition(
            template_id, version, TemplateStatus.PUBLISHED, TemplateStatus.ARCHIVED
        )

    async def get(self, template_id: UUID, version: int) -> HabitTemplateVersion | None:
        return await self._get(template_id, _versions.c.version == version)

    async def get_for_update(
        self, template_id: UUID, version: int
    ) -> HabitTemplateVersion | None:
        if not await self._lock(template_id):
            return None
        return await self.get(template_id, version)

    async def get_published(self, template_id: UUID) -> HabitTemplateVersion | None:
        return await self._get(
            template_id, _versions.c.status == TemplateStatus.PUBLISHED
        )

    async def get_published_for_instantiation(
        self, template_id: UUID, version: int
    ) -> HabitTemplateVersion | None:
        return await self._get(
            template_id,
            (_versions.c.version == version)
            & (_versions.c.status == TemplateStatus.PUBLISHED),
            lock=True,
        )

    async def list_published(
        self, *, limit: int, after: UUID | None = None, category_id: UUID | None = None
    ) -> list[HabitTemplateVersion]:
        if limit < 1:
            raise ValueError("Habit template page size must be positive")
        query = select(_versions).where(_versions.c.status == TemplateStatus.PUBLISHED)
        if after is not None:
            query = query.where(_versions.c.template_id > after)
        if category_id is not None:
            query = query.where(_versions.c.category_id == category_id)
        result = await self._connection.execute(
            query.order_by(_versions.c.template_id).limit(limit)
        )
        return [_from_row(row) for row in result.mappings()]

    async def _get(
        self, template_id: UUID, predicate: ColumnElement[bool], *, lock: bool = False
    ) -> HabitTemplateVersion | None:
        query = select(_versions).where(
            _versions.c.template_id == template_id, predicate
        )
        if lock:
            query = query.with_for_update(read=True)
        result = await self._connection.execute(query)
        row = result.mappings().one_or_none()
        return _from_row(row) if row is not None else None

    async def _lock(self, template_id: UUID) -> bool:
        result = await self._connection.execute(
            select(_templates.c.id)
            .where(_templates.c.id == template_id)
            .with_for_update()
        )
        return result.scalar_one_or_none() is not None

    async def _insert_draft(
        self, template_id: UUID, version: int, details: HabitTemplateDetails
    ) -> HabitTemplateVersion:
        await self._connection.execute(
            insert(_versions).values(
                template_id=template_id,
                version=version,
                status=TemplateStatus.DRAFT,
                **_details_values(details),
            )
        )
        return HabitTemplateVersion(template_id, version, TemplateStatus.DRAFT, details)

    async def _transition(
        self,
        template_id: UUID,
        version: int,
        previous: TemplateStatus,
        target: TemplateStatus,
    ) -> bool:
        result = await self._connection.execute(
            update(_versions)
            .where(
                _versions.c.template_id == template_id,
                _versions.c.version == version,
                _versions.c.status == previous,
            )
            .values(status=target)
            .returning(_versions.c.version)
        )
        return result.scalar_one_or_none() is not None


def _details_values(details: HabitTemplateDetails) -> dict[str, object]:
    return {
        "category_id": details.category_id,
        "activity_template_id": details.activity_template_id,
        "display_name": details.display_name,
        "description": details.description,
        "rule": _rule_adapter.dump_python(details.rule, mode="json"),
    }


def _from_row(row: RowMapping) -> HabitTemplateVersion:
    return HabitTemplateVersion(
        row["template_id"],
        row["version"],
        TemplateStatus(row["status"]),
        HabitTemplateDetails(
            row["category_id"],
            row["activity_template_id"],
            row["display_name"],
            row["description"],
            _rule_adapter.validate_python(row["rule"]),
        ),
    )
