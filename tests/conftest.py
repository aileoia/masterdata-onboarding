"""Shared fixtures: compiled catalogues, settings and a client."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po
from fastapi import FastAPI
from fastapi.testclient import TestClient

from onboarding.app import create_app
from onboarding.i18n import LOCALE_DIRECTORY, Language
from onboarding.settings import Settings


@pytest.fixture(scope="session", autouse=True)
def compiled_catalogues() -> None:
    for language in Language:
        source = LOCALE_DIRECTORY / language / "LC_MESSAGES" / "messages.po"
        with source.open("rb") as readable:
            catalogue = read_po(readable, locale=language.value)
        with source.with_suffix(".mo").open("wb") as compiled:
            write_mo(compiled, catalogue)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        public_url="https://join.example.com",
        database_path=tmp_path / "onboarding.sqlite3",
        session_secret="a secret for tests only",
    )


@pytest.fixture
def application(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(application: FastAPI) -> Iterator[TestClient]:
    # The cookies are for https only, so the client has to use it as well.
    with TestClient(
        application,
        base_url="https://join.example.com",
        raise_server_exceptions=False,
        follow_redirects=False,
    ) as opened:
        yield opened
