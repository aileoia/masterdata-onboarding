from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from sqlite3 import OperationalError

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.dialects.sqlite import dialect
from sqlalchemy.exc import IntegrityError

from onboarding.__main__ import main
from onboarding.database import (
    UtcDateTime,
    database_url,
    open_engine,
    upgrade_database,
    write_snapshot,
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


def test_a_snapshot_is_one_complete_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "50% onboarding.sqlite3"
    upgrade_database(path)
    engine = open_engine(database_url(path))
    monkeypatch.setenv("DATABASE_PATH", str(path))
    monkeypatch.setattr("sys.argv", ["masterdata-onboarding", "snapshot"])

    for label in ("first", "second"):
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE IF NOT EXISTS notes (note TEXT)"))
            connection.execute(
                text("INSERT INTO notes VALUES (:label)"), {"label": label}
            )
        assert main() == 0
    engine.dispose()

    snapshot = tmp_path / "snapshot.sqlite3"
    assert [found.name for found in tmp_path.glob("snapshot*")] == [snapshot.name]
    copy = open_engine(database_url(snapshot))
    with copy.connect() as connection:
        assert connection.execute(text("SELECT note FROM notes")).scalars().all() == [
            "first",
            "second",
        ]
    copy.dispose()


def test_a_snapshot_needs_a_database(tmp_path: Path) -> None:
    with pytest.raises(OperationalError):
        write_snapshot(tmp_path / "missing.sqlite3")

    assert not (tmp_path / "missing.sqlite3").exists()
