from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from kutimo.activities.records import ActivityRepository, ActivityValue
from kutimo.habits.instances import HabitRepository
from kutimo.habits.rules import Aggregation
from kutimo.habits.templates import HabitTemplateRepository

_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class HabitMeasurement:
    total: Decimal
    matched_records: int
    missing_measurements: int


class HabitEvaluator:
    """Measure a habit for the supplied time window and eligible activity versions."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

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
                rule = template.details.rule
                field_key = rule.field_key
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
                        template_id=template.details.activity_template_id,
                        template_versions=eligible_versions,
                        start=start,
                        end=end,
                    )
                    matched_records += len(page)
                    if field_key is not None:
                        for record in page:
                            if field_key in record.entry.values:
                                readings.append(
                                    {field_key: record.entry.values[field_key]}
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
