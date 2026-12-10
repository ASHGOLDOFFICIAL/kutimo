from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

from kutimo.activities.fields import ActivityField, ActivityFields, FieldType
from kutimo.activities.records import ActivityEntry, ActivityRepository
from kutimo.activities.templates import (
    ActivityTemplateDetails,
    ActivityTemplateRepository,
)
from kutimo.catalogue.categories import Category, CategoryRepository
from kutimo.habits.evaluation import HabitEvaluator, HabitMeasurement
from kutimo.habits.instances import Habit, HabitRepository
from kutimo.habits.rules import Aggregation, GoalParameter, HabitRule, Period
from kutimo.habits.templates import HabitTemplateDetails, HabitTemplateRepository


@pytest.mark.integration
async def test_same_records_feed_count_and_sum_for_a_supplied_window(
    migrated_postgres: URL,
) -> None:
    # Given
    engine = create_async_engine(migrated_postgres)
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = start + timedelta(days=1)
    owner, other_user = str(uuid4()), str(uuid4())
    category = Category(uuid4(), "Reading", "Reading activities")
    details = ActivityTemplateDetails(
        category.id,
        "Reading session",
        "Log time spent reading",
        ActivityFields(
            (ActivityField("minutes", "Minutes", FieldType.FLOAT, required=False),)
        ),
    )

    try:
        async with engine.begin() as connection:
            await CategoryRepository(connection).add(category)
            activity_templates = ActivityTemplateRepository(connection)
            first = await activity_templates.create(details)
            assert await activity_templates.publish(first.template_id, first.version)
            activities = ActivityRepository(connection)
            await activities.create(
                owner,
                ActivityEntry(first.template_id, first.version, start, {"minutes": 25}),
            )
            await activities.create(
                other_user,
                ActivityEntry(
                    first.template_id, first.version, start, {"minutes": 200}
                ),
            )
            second = await activity_templates.create_replacement(
                first.template_id, details
            )
            assert second is not None
            assert await activity_templates.publish(first.template_id, second.version)
            await activities.create(
                owner,
                ActivityEntry(
                    first.template_id, second.version, start, {"minutes": 10.5}
                ),
            )
            await activities.create(
                owner, ActivityEntry(first.template_id, second.version, start, {})
            )
            await activities.create(
                owner,
                ActivityEntry(first.template_id, second.version, end, {"minutes": 100}),
            )
            removed = await activities.create(
                owner,
                ActivityEntry(
                    first.template_id, second.version, start, {"minutes": 10}
                ),
            )
            assert await activities.delete(owner, removed.id)

            async def build_habit(name: str, rule: HabitRule) -> Habit:
                templates = HabitTemplateRepository(connection)
                draft = await templates.create(
                    HabitTemplateDetails(category.id, first.template_id, name, "", rule)
                )
                assert await templates.publish(draft.template_id, draft.version)
                return await HabitRepository(connection).create(
                    owner, draft.template_id, draft.version, name, {}
                )

            counted = await build_habit(
                "Read daily",
                HabitRule(
                    Aggregation.COUNT,
                    Period.DAILY,
                    lower=GoalParameter("sessions", "Sessions", default=Decimal(1)),
                ),
            )
            summed = await build_habit(
                "Read for 30 minutes",
                HabitRule(
                    Aggregation.SUM,
                    Period.DAILY,
                    field_key="minutes",
                    lower=GoalParameter("minutes", "Minutes", default=Decimal(30)),
                ),
            )

        # When
        evaluator = HabitEvaluator(engine)
        both = {first.version, second.version}
        occurrences = await evaluator.measure(
            owner, counted.id, start=start, end=end, eligible_versions=both
        )
        measurement = await evaluator.measure(
            owner, summed.id, start=start, end=end, eligible_versions=both
        )
        original = await evaluator.measure(
            owner, summed.id, start=start, end=end, eligible_versions={first.version}
        )
        inaccessible = await evaluator.measure(
            other_user, summed.id, start=start, end=end, eligible_versions=both
        )

        # Then
        assert occurrences == HabitMeasurement(Decimal(3), 3, 0)
        assert measurement == HabitMeasurement(Decimal("35.5"), 3, 1)
        assert original == HabitMeasurement(Decimal(25), 1, 0)
        assert inaccessible is None
    finally:
        await engine.dispose()
