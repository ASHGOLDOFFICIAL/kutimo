from uuid import uuid4

import pytest
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

from kutimo.catalogue.categories import Category, CategoryRepository


@pytest.mark.integration
async def test_category_metadata_round_trips_and_rolls_back(
    migrated_postgres: URL,
) -> None:
    # Given
    engine = create_async_engine(migrated_postgres)
    category = Category(uuid4(), "Reading", "Activities involving reading")
    updated = Category(category.id, "Books", category.description)

    try:
        async with engine.connect() as connection:
            repository = CategoryRepository(connection)
            async with connection.begin() as transaction:
                # When
                await repository.add(category)
                original = await repository.get(category.id)
                changed = await repository.update(updated)
                current = await repository.get(category.id)
                await transaction.rollback()

            # Then
            assert original == category
            assert changed
            assert current == updated
            assert await repository.get(category.id) is None
    finally:
        await engine.dispose()
