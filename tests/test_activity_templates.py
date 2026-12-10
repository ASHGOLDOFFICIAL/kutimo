from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

from kutimo.activities.fields import ActivityField, ActivityFields, FieldType
from kutimo.activities.templates import (
    ActivityTemplateDetails,
    ActivityTemplateRepository,
    TemplateStatus,
)
from kutimo.catalogue.categories import Category, CategoryRepository


@pytest.mark.integration
async def test_publishing_replacement_preserves_the_previous_template_version(
    migrated_postgres: URL,
) -> None:
    # Given
    engine = create_async_engine(migrated_postgres)
    category = Category(uuid4(), "Reading", "Reading activities")
    original = ActivityTemplateDetails(
        category.id,
        "Reading session",
        "Log reading time",
        ActivityFields(
            (
                ActivityField(
                    "minutes",
                    "Minutes read",
                    FieldType.FLOAT,
                    required=True,
                    unit="min",
                    minimum=Decimal("0.5"),
                ),
            )
        ),
    )
    replacement = replace(original, display_name="Book session")

    try:
        async with engine.begin() as connection:
            await CategoryRepository(connection).add(category)
            repository = ActivityTemplateRepository(connection)
            draft = await repository.create(original)
            template_id = draft.template_id

            # When
            before_publish = await repository.get_published(template_id)
            published_original = await repository.publish(template_id, draft.version)
            new_draft = await repository.create_replacement(template_id, original)
            assert new_draft is not None
            visible_with_draft = await repository.list_published(
                limit=10, category_id=category.id
            )
            edited = await repository.update_draft(
                template_id, new_draft.version, replacement
            )
            duplicate_draft = await repository.create_replacement(template_id, original)
            still_published = await repository.get_published(template_id)
            stale_publish = await repository.publish(template_id, draft.version)
            published_replacement = await repository.publish(
                template_id, new_draft.version
            )
            current = await repository.get_published(template_id)
            listed = await repository.list_published(limit=1, category_id=category.id)
            after_current = await repository.list_published(
                limit=1, category_id=category.id, after=template_id
            )
            historical = await repository.get(template_id, draft.version)
            stale_edit = await repository.update_draft(
                template_id, draft.version, replacement
            )

            # Then
            assert draft.status == TemplateStatus.DRAFT
            assert before_publish is None
            assert published_original and edited
            assert new_draft.version == 2
            assert duplicate_draft is None
            assert still_published == replace(draft, status=TemplateStatus.PUBLISHED)
            assert visible_with_draft == [still_published]
            assert not stale_publish
            assert published_replacement
            assert current == replace(
                new_draft, details=replacement, status=TemplateStatus.PUBLISHED
            )
            assert historical == replace(draft, status=TemplateStatus.ARCHIVED)
            assert listed == [current]
            assert after_current == []
            assert not stale_edit
    finally:
        await engine.dispose()
