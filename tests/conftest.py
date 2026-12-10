from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, make_url
from testcontainers.community.postgres import PostgresContainer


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
