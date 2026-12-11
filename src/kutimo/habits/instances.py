from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import TypeAdapter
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
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql.elements import ColumnElement

from kutimo.habits.templates import HabitTemplateRepository

_habits = Table(
    "habits",
    MetaData(),
    Column("id", Uuid, primary_key=True),
    Column("owner_id", Text, nullable=False),
    Column("template_id", Uuid, nullable=False),
    Column("template_version", Integer, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("goal_parameters", JSONB, nullable=False),
    Column("time_zone", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("deactivated_at", DateTime(timezone=True)),
)
_goal_adapter = TypeAdapter(dict[str, Decimal])


class HabitTemplateUnavailable(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Habit:
    id: UUID
    owner_id: str
    template_id: UUID
    template_version: int
    display_name: str
    goal_parameters: Mapping[str, Decimal]
    time_zone: str
    created_at: datetime
    deactivated_at: datetime | None


class HabitRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def create(
        self,
        owner_id: str,
        template_id: UUID,
        template_version: int,
        display_name: str,
        goal_parameters: Mapping[str, Decimal],
        time_zone: str = "UTC",
    ) -> Habit:
        if not owner_id.strip():
            raise ValueError("Habit owner is required")
        _validate_name(display_name)
        _validate_time_zone(time_zone)
        template = await HabitTemplateRepository(
            self._connection
        ).get_published_for_instantiation(template_id, template_version)
        if template is None:
            raise HabitTemplateUnavailable("Published habit template version not found")
        configured = template.details.rule.configure(goal_parameters)
        result = await self._connection.execute(
            insert(_habits)
            .values(
                id=uuid4(),
                owner_id=owner_id,
                template_id=template_id,
                template_version=template_version,
                display_name=display_name,
                goal_parameters={key: str(value) for key, value in configured.items()},
                time_zone=time_zone,
            )
            .returning(_habits)
        )
        return _from_row(result.mappings().one())

    async def get(self, owner_id: str, habit_id: UUID) -> Habit | None:
        result = await self._connection.execute(
            select(_habits).where(_owned_habit(owner_id, habit_id))
        )
        row = result.mappings().one_or_none()
        return _from_row(row) if row is not None else None

    async def list(
        self,
        owner_id: str,
        *,
        limit: int,
        after: UUID | None = None,
        show_inactive: bool = False,
    ) -> list[Habit]:
        if limit < 1:
            raise ValueError("Habit page size must be positive")
        query = select(_habits).where(_habits.c.owner_id == owner_id)
        if not show_inactive:
            query = query.where(_habits.c.deactivated_at.is_(None))
        if after is not None:
            query = query.where(_habits.c.id > after)
        result = await self._connection.execute(
            query.order_by(_habits.c.id).limit(limit)
        )
        return [_from_row(row) for row in result.mappings()]

    async def rename(
        self, owner_id: str, habit_id: UUID, display_name: str
    ) -> Habit | None:
        _validate_name(display_name)
        result = await self._connection.execute(
            update(_habits)
            .where(_owned_habit(owner_id, habit_id), _habits.c.deactivated_at.is_(None))
            .values(display_name=display_name)
            .returning(_habits)
        )
        row = result.mappings().one_or_none()
        return _from_row(row) if row is not None else None

    async def deactivate(self, owner_id: str, habit_id: UUID) -> Habit | None:
        result = await self._connection.execute(
            update(_habits)
            .where(_owned_habit(owner_id, habit_id), _habits.c.deactivated_at.is_(None))
            .values(deactivated_at=func.now())
            .returning(_habits)
        )
        row = result.mappings().one_or_none()
        return _from_row(row) if row is not None else None


def _owned_habit(owner_id: str, habit_id: UUID) -> ColumnElement[bool]:
    return (_habits.c.owner_id == owner_id) & (_habits.c.id == habit_id)


def _validate_name(display_name: str) -> None:
    if not display_name.strip():
        raise ValueError("A habit display name is required")


def _validate_time_zone(time_zone: str) -> None:
    if not time_zone.strip():
        raise ValueError("A habit time zone is required")
    try:
        ZoneInfo(time_zone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Habit time zone must be a valid IANA time zone") from None


def _from_row(row: RowMapping) -> Habit:
    return Habit(
        row["id"],
        row["owner_id"],
        row["template_id"],
        row["template_version"],
        row["display_name"],
        _goal_adapter.validate_python(row["goal_parameters"]),
        row["time_zone"],
        row["created_at"],
        row["deactivated_at"],
    )
