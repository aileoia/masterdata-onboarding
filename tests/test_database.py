from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.dialects.sqlite import dialect
from sqlalchemy.exc import IntegrityError

from onboarding.database import (
    UtcDateTime,
    database_url,
    open_engine,
    upgrade_database,
)
from onboarding.models import Invite


def test_migrates_an_empty_database_and_again_without_effect(tmp_path: Path) -> None:
    path = tmp_path / "100% new.sqlite3"

    upgrade_database(path)
    upgrade_database(path)

    engine = open_engine(database_url(path))
    assert "alembic_version" in inspect(engine).get_table_names()
    engine.dispose()


def test_every_connection_has_the_pragmas(tmp_path: Path) -> None:
    engine = open_engine(database_url(tmp_path / "onboarding.sqlite3"))

    with engine.connect() as connection:
        assert connection.scalar(text("PRAGMA journal_mode")) == "wal"
        assert connection.scalar(text("PRAGMA foreign_keys")) == 1
        assert connection.scalar(text("PRAGMA busy_timeout")) == 5000
        assert connection.scalar(text("PRAGMA secure_delete")) == 1
    engine.dispose()


def test_timestamps_are_stored_and_read_as_utc() -> None:
    column = UtcDateTime()
    noon_in_dresden = datetime(2026, 12, 1, 12, tzinfo=timezone(timedelta(hours=1)))

    stored = column.process_bind_param(noon_in_dresden, dialect())

    assert stored == datetime(2026, 12, 1, 11, tzinfo=UTC)
    read = column.process_result_value(datetime(2026, 12, 1, 11), dialect())
    assert read == noon_in_dresden
    with pytest.raises(ValueError, match="timezone"):
        column.process_bind_param(datetime(2026, 12, 1, 12), dialect())


def test_the_migrations_make_the_tables_of_the_models(tmp_path: Path) -> None:
    path = tmp_path / "onboarding.sqlite3"
    upgrade_database(path)
    engine = open_engine(database_url(path))

    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        assert compare_metadata(context, Invite.metadata) == []
    engine.dispose()


def test_the_database_refuses_an_unknown_state(tmp_path: Path) -> None:
    path = tmp_path / "onboarding.sqlite3"
    upgrade_database(path)
    engine = open_engine(database_url(path))

    with engine.connect() as connection, pytest.raises(IntegrityError):
        connection.execute(
            text(
                "INSERT INTO invites (id, token_sha256, label, created_by,"
                " created_at, expires_at, state) VALUES"
                " ('1', :hash, '', 'anna', '2027-01-08', '2027-01-09', 'lost')"
            ),
            {"hash": "0" * 64},
        )
    engine.dispose()
