import pytest
from pydantic import ValidationError

from kutimo.database import DatabaseSettings


def test_database_settings_preserve_password_delimiters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given
    password = "synthetic@password:/?#%"
    monkeypatch.setenv("DATABASE_HOST", "postgres")
    monkeypatch.setenv("DATABASE_PORT", "5432")
    monkeypatch.setenv("DATABASE_NAME", "kutimo")
    monkeypatch.setenv("DATABASE_USER", "tracker")
    monkeypatch.setenv("DATABASE_PASSWORD", password)

    # When
    settings = DatabaseSettings.from_environment()
    url = settings.sqlalchemy_url()

    # Then
    assert (url.drivername, url.host, url.port, url.database, url.username) == (
        "postgresql+psycopg",
        "postgres",
        5432,
        "kutimo",
        "tracker",
    )
    assert url.password == password
    assert password not in repr(settings)
    assert password not in str(url)


def test_database_settings_reject_an_invalid_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given
    monkeypatch.setenv("DATABASE_HOST", "postgres")
    monkeypatch.setenv("DATABASE_PORT", "65536")
    monkeypatch.setenv("DATABASE_NAME", "kutimo")
    monkeypatch.setenv("DATABASE_USER", "tracker")
    monkeypatch.setenv("DATABASE_PASSWORD", "synthetic")

    # When
    with pytest.raises(ValidationError) as error:
        DatabaseSettings.from_environment()

    # Then
    assert error.value.errors()[0]["loc"] == ("port",)
