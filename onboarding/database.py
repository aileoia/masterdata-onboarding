"""The SQLite database: engine, sessions, timestamps and migrations."""

import logging
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import DateTime, Dialect, Engine, create_engine, event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import ConnectionPoolEntry
from sqlalchemy.types import TypeDecorator

from alembic import command
from alembic.config import Config

logger: logging.Logger = logging.getLogger(__name__)

REPOSITORY: Path = Path(__file__).resolve().parent.parent
PRAGMAS: tuple[str, ...] = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=5000",
    # Deleted form values are overwritten, not only marked as free space.
    "PRAGMA secure_delete=ON",
)


class UtcDateTime(TypeDecorator[datetime]):
    """A moment in time: SQLite keeps no timezone, so store and read UTC."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("a timestamp needs a timezone")
        return value.astimezone(UTC)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    """The base of every table of the service."""

    type_annotation_map = {datetime: UtcDateTime}


def set_pragmas(connection: DBAPIConnection, _entry: ConnectionPoolEntry) -> None:
    cursor = connection.cursor()
    for pragma in PRAGMAS:
        cursor.execute(pragma)
    cursor.close()


def database_url(path: Path) -> str:
    return f"sqlite:///{path}"


def open_engine(url: str) -> Engine:
    # A failed statement must not write form values into the log.
    engine = create_engine(url, hide_parameters=True)
    event.listen(engine, "connect", set_pragmas)
    return engine


def write_snapshot(database_path: Path) -> Path:
    """A consistent copy next to the database, for a backup while it is in use."""
    snapshot = database_path.with_name("snapshot.sqlite3")
    unfinished = database_path.with_name("snapshot.unfinished")
    unfinished.unlink(missing_ok=True)
    # mode=ro: a wrong path fails instead of making an empty database.
    source_address = f"file:{quote(str(database_path))}?mode=ro"
    with (
        closing(sqlite3.connect(source_address, uri=True)) as source,
        closing(sqlite3.connect(unfinished)) as target,
    ):
        source.backup(target)
        # One file only, without a write-ahead log beside it.
        target.execute("PRAGMA journal_mode=DELETE")
    unfinished.replace(snapshot)
    return snapshot


def empty_write_ahead_log(engine: Engine) -> None:
    """Move every change into the database file, so that no deleted value stays."""
    with engine.connect() as connection:
        outside = connection.execution_options(isolation_level="AUTOCOMMIT")
        busy = outside.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)").scalar_one()
    if busy:
        # Somebody was reading; the next decision or housekeeping does it.
        logger.warning("event=write_ahead_log_busy")


def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


def upgrade_database(path: Path) -> None:
    """Apply every migration the database at this path does not have yet."""
    configuration = Config(str(REPOSITORY / "alembic.ini"))
    # The configuration file treats a percent sign as the start of a reference.
    configuration.set_main_option(
        "sqlalchemy.url", database_url(path).replace("%", "%%")
    )
    command.upgrade(configuration, "head")
