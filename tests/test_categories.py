from collections.abc import Iterator
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, make_url
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

from kutimo.catalogue.categories import Category, CategoryRepository


@pytest.fixture(scope="session")
def migrated_postgres() -> Iterator[URL]:
    with PostgresContainer(
        "docker.io/library/postgres:17", driver="psycopg"
    ) as postgres:
        url = make_url(postgres.get_connection_url())
        assert url.host and url.port and url.database and url.username and url.password
        with pytest.MonkeyPatch.context() as env:
            env.setenv("DATABASE_HOST", url.host)
            env.setenv("DATABASE_PORT", str(url.port))
            env.setenv("DATABASE_NAME", url.database)
            env.setenv("DATABASE_USER", url.username)
            env.setenv("DATABASE_PASSWORD", url.password)
            command.upgrade(Config("alembic.ini"), "head")
        yield url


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
