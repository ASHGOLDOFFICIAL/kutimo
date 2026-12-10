from typing import Annotated

from pydantic import Field, SecretStr, StringConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

NonEmptyString = Annotated[str, StringConstraints(min_length=1)]


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DATABASE_", hide_input_in_errors=True)

    host: NonEmptyString
    port: Annotated[int, Field(ge=1, le=65535)]
    name: NonEmptyString
    user: NonEmptyString
    password: Annotated[SecretStr, Field(min_length=1)]

    @classmethod
    def from_environment(cls) -> "DatabaseSettings":
        # BaseSettings supplies the required constructor fields from the environment.
        return cls()  # pyright: ignore[reportCallIssue]

    def sqlalchemy_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.user,
            password=self.password.get_secret_value(),
            host=self.host,
            port=self.port,
            database=self.name,
        )
