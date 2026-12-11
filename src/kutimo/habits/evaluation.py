from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kutimo.activities.fields import FieldType
from kutimo.activities.records import ActivityRepository, ActivityValue
from kutimo.activities.templates import ActivityTemplateRepository
from kutimo.habits.instances import HabitRepository
from kutimo.habits.rules import Aggregation, HabitRule, Period
from kutimo.habits.templates import HabitTemplateRepository

_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class HabitMeasurement:
    total: Decimal
    matched_records: int
    missing_measurements: int


@dataclass(frozen=True, slots=True)
class HabitEvaluation:
    start: datetime
    end: datetime
    measurement: HabitMeasurement
    complete: bool
    closed: bool


def period_window(
    period: Period, time_zone: str, at: datetime
) -> tuple[datetime, datetime]:
    """Return the half-open calendar period containing ``at`` in ``time_zone``."""
    if at.utcoffset() is None:
        raise ValueError("Evaluation time must include a UTC offset")
    zone = ZoneInfo(time_zone)
    local = at.astimezone(zone)
    day = local.date()
    if period == Period.DAILY:
        first = day
        next_first = day + timedelta(days=1)
    elif period == Period.WEEKLY:
        first = day - timedelta(days=day.weekday())
        next_first = first + timedelta(days=7)
    else:
        first = date(day.year, day.month, 1)
        next_first = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    start = datetime.combine(first, time.min, zone)
    end = datetime.combine(next_first, time.min, zone)
    return start.astimezone(UTC), end.astimezone(UTC)


class HabitEvaluator:
    """Evaluate a habit from its pinned rule and the owner's active records."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def evaluate(
        self, owner_id: str, habit_id: UUID, *, at: datetime
    ) -> HabitEvaluation | None:
        if at.utcoffset() is None:
            raise ValueError("Evaluation time must include a UTC offset")
        async with self._engine.connect() as connection:
            await connection.execution_options(isolation_level="REPEATABLE READ")
            async with connection.begin():
                return await self._evaluate(connection, owner_id, habit_id, at)

    async def evaluate_with_streak(
        self, owner_id: str, habit_id: UUID, *, at: datetime
    ) -> tuple[HabitEvaluation, int] | None:
        """Read progress and its streak from the same database snapshot."""
        if at.utcoffset() is None:
            raise ValueError("Evaluation time must include a UTC offset")
        async with self._engine.connect() as connection:
            await connection.execution_options(isolation_level="REPEATABLE READ")
            async with connection.begin():
                evaluation = await self._evaluate(connection, owner_id, habit_id, at)
                if evaluation is None:
                    return None
                streak = await self._current_streak(connection, owner_id, habit_id, at)
                if streak is None:
                    return None
                return evaluation, streak

    async def current_streak(
        self, owner_id: str, habit_id: UUID, *, at: datetime
    ) -> int | None:
        """Count consecutive completed closed periods from one consistent snapshot."""
        if at.utcoffset() is None:
            raise ValueError("Evaluation time must include a UTC offset")
        async with self._engine.connect() as connection:
            await connection.execution_options(isolation_level="REPEATABLE READ")
            async with connection.begin():
                return await self._current_streak(connection, owner_id, habit_id, at)

    async def _current_streak(
        self,
        connection: AsyncConnection,
        owner_id: str,
        habit_id: UUID,
        at: datetime,
    ) -> int | None:
        habit = await HabitRepository(connection).get(owner_id, habit_id)
        if habit is None:
            return None
        template = await HabitTemplateRepository(connection).get(
            habit.template_id, habit.template_version
        )
        if template is None:
            raise RuntimeError("Habit references a missing template version")
        start, end = period_window(template.details.rule.period, habit.time_zone, at)
        probe = at if end <= at.astimezone(UTC) else start - timedelta(microseconds=1)
        streak = 0
        while True:
            evaluation = await self._evaluate(
                connection, owner_id, habit_id, probe, closed_at=at
            )
            if (
                evaluation is None
                or evaluation.start < habit.created_at
                or not evaluation.closed
                or not evaluation.complete
            ):
                return streak
            streak += 1
            probe = evaluation.start - timedelta(microseconds=1)

    async def measure(
        self,
        owner_id: str,
        habit_id: UUID,
        *,
        start: datetime,
        end: datetime,
        eligible_versions: Collection[int],
    ) -> HabitMeasurement | None:
        async with self._engine.connect() as connection:
            await connection.execution_options(isolation_level="REPEATABLE READ")
            async with connection.begin():
                habit = await HabitRepository(connection).get(owner_id, habit_id)
                if habit is None:
                    return None
                template = await HabitTemplateRepository(connection).get(
                    habit.template_id, habit.template_version
                )
                if template is None:
                    raise RuntimeError("Habit references a missing template version")
                return await _measure(
                    connection,
                    owner_id,
                    template.details.activity_template_id,
                    template.details.rule,
                    start,
                    end,
                    eligible_versions,
                )

    async def _evaluate(
        self,
        connection: AsyncConnection,
        owner_id: str,
        habit_id: UUID,
        at: datetime,
        *,
        closed_at: datetime | None = None,
    ) -> HabitEvaluation | None:
        habit = await HabitRepository(connection).get(owner_id, habit_id)
        if habit is None:
            return None
        template = await HabitTemplateRepository(connection).get(
            habit.template_id, habit.template_version
        )
        if template is None:
            raise RuntimeError("Habit references a missing template version")
        rule = template.details.rule
        start, end = period_window(rule.period, habit.time_zone, at)
        versions = await ActivityTemplateRepository(connection).list_versions(
            template.details.activity_template_id
        )
        if rule.aggregation == Aggregation.COUNT:
            eligible = {version.version for version in versions}
        else:
            eligible = {
                version.version
                for version in versions
                if any(
                    field.key == rule.field_key
                    and field.field_type in {FieldType.INTEGER, FieldType.FLOAT}
                    and all(
                        parameter.unit == field.unit for parameter in rule.parameters
                    )
                    for field in version.details.fields.fields
                )
            }
        measurement = await _measure(
            connection,
            owner_id,
            template.details.activity_template_id,
            rule,
            start,
            end,
            eligible,
        )
        return HabitEvaluation(
            start,
            end,
            measurement,
            rule.meets_goal(measurement.total, habit.goal_parameters),
            end <= (closed_at or at).astimezone(UTC),
        )


async def _measure(
    connection: AsyncConnection,
    owner_id: str,
    template_id: UUID,
    rule: HabitRule,
    start: datetime,
    end: datetime,
    eligible_versions: Collection[int],
) -> HabitMeasurement:
    activities = ActivityRepository(connection)
    before: tuple[datetime, UUID] | None = None
    matched_records = 0
    missing_measurements = 0
    readings: list[dict[str, ActivityValue]] = []
    while True:
        page = await activities.list(
            owner_id,
            limit=_PAGE_SIZE,
            before=before,
            template_id=template_id,
            template_versions=eligible_versions,
            start=start,
            end=end,
        )
        matched_records += len(page)
        if rule.field_key is not None:
            for record in page:
                if rule.field_key in record.entry.values:
                    readings.append(
                        {rule.field_key: record.entry.values[rule.field_key]}
                    )
                else:
                    missing_measurements += 1
        if len(page) < _PAGE_SIZE:
            break
        last = page[-1]
        before = (last.entry.occurred_at, last.id)

    total = (
        Decimal(matched_records)
        if rule.aggregation == Aggregation.COUNT
        else rule.aggregate(readings)
    )
    return HabitMeasurement(total, matched_records, missing_measurements)
