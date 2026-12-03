"""Database connection settings.

Precedence: ``DATABASE_URL`` (full connection string) overrides individual
``DB_*`` vars. The ``url`` computed property normalizes ``postgres://`` and
``postgresql://`` schemes to ``postgresql+psycopg://`` for SQLAlchemy.

There is no default password. The boot refuses the dev stack's old default
(``ai``) unless ``RUNTIME_ENV=dev`` (``app._boot``).
"""

from __future__ import annotations

from urllib.parse import quote

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    url_override: str | None = Field(default=None, alias="DATABASE_URL")
    driver: str = Field(default="postgresql+psycopg", alias="DB_DRIVER")
    user: str = Field(default="ai", alias="DB_USER")
    password: str = Field(default="", alias="DB_PASS")
    host: str = Field(default="localhost", alias="DB_HOST")
    port: int = Field(default=5432, alias="DB_PORT")
    database: str = Field(default="ai", alias="DB_DATABASE")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def url(self) -> str:
        if self.url_override:
            raw = self.url_override
            if raw.startswith("postgres://"):
                return "postgresql+psycopg://" + raw[len("postgres://") :]
            if raw.startswith("postgresql://"):
                return "postgresql+psycopg://" + raw[len("postgresql://") :]
            return raw
        return (
            f"{self.driver}://{self.user}:{quote(self.password, safe='')}"
            f"@{self.host}:{self.port}/{self.database}"
        )
