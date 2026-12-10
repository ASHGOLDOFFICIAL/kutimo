from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import URL, select
from sqlalchemy.ext.asyncio import create_async_engine

from kutimo.activities.fields import ActivityField, ActivityFields, FieldType
from kutimo.activities.records import (
    ActivityEntry,
    ActivityRepository,
    ActivityTemplateUnavailable,
    records,
)
from kutimo.activities.templates import (
    ActivityTemplateDetails,
    ActivityTemplateRepository,
)
from kutimo.catalogue.categories import Category, CategoryRepository


@pytest.mark.integration
async def test_backdated_activity_retains_its_template_version_and_is_private(
    migrated_postgres: URL,
) -> None:
    # Given
    engine = create_async_engine(migrated_postgres)
    category = Category(uuid4(), "Reading", "Reading activities")
    details = ActivityTemplateDetails(
        category.id,
        "Reading session",
        "Log time spent reading",
        ActivityFields(
            (
                ActivityField(
                    "minutes", "Minutes read", FieldType.INTEGER, required=True
                ),
            )
        ),
    )
    occurred_at = datetime.now(UTC).replace(microsecond=0) - timedelta(days=7)
    owner = str(uuid4())
    other_user = str(uuid4())

    try:
        async with engine.begin() as connection:
            await CategoryRepository(connection).add(category)
            templates = ActivityTemplateRepository(connection)
            draft = await templates.create(details)
            activities = ActivityRepository(connection)

            # When
            entry = ActivityEntry(
                draft.template_id, draft.version, occurred_at, {"minutes": 25}
            )
            with pytest.raises(ActivityTemplateUnavailable):
                await activities.create(owner, entry)
            assert await templates.publish(draft.template_id, draft.version)
            with pytest.raises(ValueError, match="type integer"):
                await activities.create(
                    owner,
                    ActivityEntry(
                        draft.template_id, draft.version, occurred_at, {"minutes": "25"}
                    ),
                )
            recorded = await activities.create(owner, entry)
            same_time = await activities.create(owner, entry)
            await activities.create(other_user, entry)
            replacement = await templates.create_replacement(draft.template_id, details)
            assert replacement is not None
            assert await templates.publish(replacement.template_id, replacement.version)
            with pytest.raises(ActivityTemplateUnavailable):
                await activities.create(owner, entry)

        async with engine.connect() as connection:
            activities = ActivityRepository(connection)
            owned_record = await activities.get(owner, recorded.id)
            other_users_record = await activities.get(other_user, recorded.id)
            first_page = await activities.list(owner, limit=1)
            first_record = first_page[0]
            second_page = await activities.list(
                owner, limit=1, before=(first_record.entry.occurred_at, first_record.id)
            )

            # Then
            assert owned_record == recorded
            assert recorded.entry == entry
            assert other_users_record is None
            assert first_page + second_page == sorted(
                [recorded, same_time], key=lambda activity: activity.id, reverse=True
            )
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_only_owner_can_edit_against_original_version_and_mark_activity_deleted(
    migrated_postgres: URL,
) -> None:
    # Given
    engine = create_async_engine(migrated_postgres)
    category = Category(uuid4(), "Running", "Running activities")
    original = ActivityTemplateDetails(
        category.id,
        "Run",
        "Log running duration",
        ActivityFields(
            (ActivityField("minutes", "Minutes", FieldType.INTEGER, required=True),)
        ),
    )
    revised = replace(
        original,
        fields=ActivityFields(
            (ActivityField("distance", "Distance", FieldType.FLOAT, required=True),)
        ),
    )
    occurred_at = datetime.now(UTC) - timedelta(days=3)
    corrected_at = occurred_at - timedelta(days=1)
    owner = str(uuid4())
    other_user = str(uuid4())

    try:
        async with engine.begin() as connection:
            await CategoryRepository(connection).add(category)
            templates = ActivityTemplateRepository(connection)
            draft = await templates.create(original)
            assert await templates.publish(draft.template_id, draft.version)
            activities = ActivityRepository(connection)
            entry = ActivityEntry(
                draft.template_id, draft.version, occurred_at, {"minutes": 30}
            )
            activity = await activities.create(owner, entry)
            replacement = await templates.create_replacement(draft.template_id, revised)
            assert replacement is not None
            assert await templates.publish(draft.template_id, replacement.version)

            # When
            other_edit = await activities.update(
                other_user,
                activity.id,
                occurred_at=corrected_at,
                values={"minutes": 35},
            )
            other_delete = await activities.delete(other_user, activity.id)
            with pytest.raises(ValueError, match="unknown fields"):
                await activities.update(
                    owner, activity.id, occurred_at=corrected_at, values={"distance": 4}
                )
            edited = await activities.update(
                owner, activity.id, occurred_at=corrected_at, values={"minutes": 35}
            )
            deleted = await activities.delete(owner, activity.id)
            deleted_again = await activities.delete(owner, activity.id)
            edit_after_delete = await activities.update(
                owner, activity.id, occurred_at=occurred_at, values={"minutes": 30}
            )

        async with engine.connect() as connection:
            activities = ActivityRepository(connection)
            visible = await activities.get(owner, activity.id)
            history = await activities.list(owner, limit=10)
            result = await connection.execute(
                select(records.c.deleted_at).where(records.c.id == activity.id)
            )
            deleted_at = result.scalar_one()

            # Then
            assert other_edit is None
            assert not other_delete
            assert edited == replace(
                activity,
                entry=replace(entry, occurred_at=corrected_at, values={"minutes": 35}),
            )
            assert deleted and not deleted_again
            assert edit_after_delete is None
            assert visible is None
            assert history == []
            assert deleted_at is not None
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_evaluation_window_limits_candidates_by_owner_template_and_occurrence(
    migrated_postgres: URL,
) -> None:
    # Given
    engine = create_async_engine(migrated_postgres)
    category = Category(uuid4(), "Reading", "Reading activities")
    details = ActivityTemplateDetails(
        category.id, "Reading session", "Log a reading session", ActivityFields(())
    )
    owner = str(uuid4())
    other_user = str(uuid4())
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = start + timedelta(days=1)

    try:
        async with engine.begin() as connection:
            await CategoryRepository(connection).add(category)
            templates = ActivityTemplateRepository(connection)
            first = await templates.create(details)
            different = await templates.create(details)
            assert await templates.publish(first.template_id, first.version)
            assert await templates.publish(different.template_id, different.version)
            repository = ActivityRepository(connection)
            at_start = ActivityEntry(first.template_id, first.version, start, {})
            await repository.create(owner, at_start)
            await repository.create(
                owner, replace(at_start, occurred_at=start - timedelta(microseconds=1))
            )
            await repository.create(owner, replace(at_start, occurred_at=end))
            await repository.create(other_user, at_start)
            await repository.create(
                owner, replace(at_start, template_id=different.template_id)
            )
            deleted = await repository.create(owner, at_start)
            assert await repository.delete(owner, deleted.id)
            replacement = await templates.create_replacement(first.template_id, details)
            assert replacement is not None
            assert await templates.publish(first.template_id, replacement.version)
            inside = replace(
                at_start,
                template_version=replacement.version,
                occurred_at=end - timedelta(microseconds=1),
            )
            await repository.create(owner, inside)

            # When
            newest = await repository.list(
                owner, limit=1, template_id=first.template_id, start=start, end=end
            )
            last = newest[0]
            earlier = await repository.list(
                owner,
                limit=10,
                template_id=first.template_id,
                start=start,
                end=end,
                before=(last.entry.occurred_at, last.id),
            )

            # Then
            assert [record.entry for record in newest + earlier] == [inside, at_start]
    finally:
        await engine.dispose()
