"""The settings of the service, read from the environment once at start."""

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


class SettingsError(Exception):
    """A setting is missing or not usable; the message names it."""


@dataclass(frozen=True)
class Settings:
    public_url: str
    """The service's own address, without a slash at the end."""
    database_path: Path
    session_secret: str = field(repr=False)
    log_level: str = "INFO"

    @property
    def secure_cookies(self) -> bool:
        return not self.public_url.startswith("http://localhost")


def required(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name, "").strip()
    if not value:
        raise SettingsError(f"{name} is not set")
    return value


def optional(environment: Mapping[str, str], name: str, default: str) -> str:
    return environment.get(name, "").strip() or default


def secret(environment: Mapping[str, str], name: str, default: str) -> str:
    """The stripped content of the file the setting names."""
    path = Path(optional(environment, name, default))
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise SettingsError(f"{name}: cannot read {path} ({error.strerror})") from error
    if not value:
        raise SettingsError(f"{name}: {path} is empty")
    return value


def public_url(environment: Mapping[str, str]) -> str:
    value = required(environment, "PUBLIC_URL").rstrip("/")
    if not value.startswith(("https://", "http://localhost")):
        raise SettingsError(
            "PUBLIC_URL must start with https:// (or http://localhost for development)"
        )
    return value


def log_level(environment: Mapping[str, str]) -> str:
    value = optional(environment, "LOG_LEVEL", "INFO").upper()
    if value not in logging.getLevelNamesMapping():
        raise SettingsError(f"LOG_LEVEL: {value} is not a log level")
    return value


def database_path(environment: Mapping[str, str]) -> Path:
    return Path(optional(environment, "DATABASE_PATH", "/data/onboarding.sqlite3"))


def load_settings(environment: Mapping[str, str]) -> Settings:
    return Settings(
        public_url=public_url(environment),
        database_path=database_path(environment),
        session_secret=secret(
            environment, "SESSION_SECRET_FILE", "/run/secrets/session_secret"
        ),
        log_level=log_level(environment),
    )
