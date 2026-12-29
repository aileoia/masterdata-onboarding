"""The current time, passed in so that tests can stop it."""

from collections.abc import Callable
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

LOCAL_TIME: ZoneInfo = ZoneInfo("Europe/Berlin")

type Clock = Callable[[], datetime]


def local_today(clock: Clock) -> date:
    return clock().astimezone(LOCAL_TIME).date()


def utc_now() -> datetime:
    return datetime.now(UTC)
