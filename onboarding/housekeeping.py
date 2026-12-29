"""Deleting what is no longer needed, at start and every hour."""

import asyncio
import logging
from datetime import datetime

from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session, sessionmaker

from onboarding.clock import Clock
from onboarding.database import empty_write_ahead_log
from onboarding.invites import LISTED_AFTER_THE_END
from onboarding.models import Application, Invite, InviteState

SECONDS_BETWEEN_RUNS: float = 3600.0

logger: logging.Logger = logging.getLogger(__name__)


def delete_old_invites(session: Session, now: datetime) -> int:
    """Delete the invites nobody used, 30 days after their last day."""
    deleted = session.scalars(
        delete(Invite)
        .where(
            Invite.state != InviteState.USED,
            Invite.expires_at < now - LISTED_AFTER_THE_END,
            Invite.id.not_in(select(Application.invite_id)),
        )
        .returning(Invite.id)
    ).all()
    session.commit()
    return len(deleted)


def housekeeping(engine: Engine, sessions: sessionmaker[Session], clock: Clock) -> int:
    with sessions() as session:
        deleted = delete_old_invites(session, clock())
    empty_write_ahead_log(engine)
    logger.info("event=housekeeping deleted_invites=%s", deleted)
    return deleted


async def housekeeping_loop(
    engine: Engine, sessions: sessionmaker[Session], clock: Clock
) -> None:
    while True:
        try:
            await asyncio.to_thread(housekeeping, engine, sessions, clock)
        except Exception as error:
            # The next run may work; the service itself goes on.
            logger.error("event=housekeeping_failed error=%s", type(error).__name__)
        await asyncio.sleep(SECONDS_BETWEEN_RUNS)
