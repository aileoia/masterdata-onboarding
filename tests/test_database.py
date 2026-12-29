from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.dialects.sqlite import dialect

from onboarding.database import (
    UtcDateTime,
    database_url,
    open_engine,
    upgrade_database,
)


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
