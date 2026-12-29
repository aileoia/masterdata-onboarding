"""One-time invites: made, found by their token, revoked and listed.

The token is in nobody's hands but the family's: the database holds its hash,
and no log line names it.
"""

import hashlib
import logging
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from onboarding.models import Invite, InviteState

TOKEN_BYTES: int = 32
MAXIMUM_LABEL_LENGTH: int = 100
MINIMUM_DAYS: int = 1
MAXIMUM_DAYS: int = 60
LISTED_AFTER_THE_END: timedelta = timedelta(days=30)

logger: logging.Logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CreatedInvite:
    invite: Invite
    # Known only now; afterwards only its hash is left.
    token: str


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_invite(
    session: Session, label: str, days: int, username: str, now: datetime
) -> CreatedInvite:
    if not MINIMUM_DAYS <= days <= MAXIMUM_DAYS:
        raise ValueError(
            f"an invite is valid for {MINIMUM_DAYS} to {MAXIMUM_DAYS} days"
        )
    token = secrets.token_urlsafe(TOKEN_BYTES)
    invite = Invite(
        id=str(uuid.uuid4()),
        token_sha256=token_hash(token),
        label=label,
        created_by=username,
        created_at=now,
        expires_at=now + timedelta(days=days),
        state=InviteState.OPEN,
    )
    session.add(invite)
    session.commit()
    logger.info("event=invite_created invite=%s staff=%s", invite.id, username)
    return CreatedInvite(invite, token)


def find_open_invite(session: Session, token: str, now: datetime) -> Invite | None:
    """The invite of a token, unless it is unknown, used, revoked or expired."""
    return session.scalar(
        select(Invite).where(
            Invite.token_sha256 == token_hash(token),
            Invite.state == InviteState.OPEN,
            Invite.expires_at > now,
        )
    )


def revoke_invite(
    session: Session, invite_id: str, username: str, now: datetime
) -> bool:
    """Revoke an open invite; False when it is not open (any more)."""
    revoked = session.scalar(
        update(Invite)
        .where(
            Invite.id == invite_id,
            Invite.state == InviteState.OPEN,
            Invite.expires_at > now,
        )
        .values(state=InviteState.REVOKED, revoked_by=username, revoked_at=now)
        .returning(Invite.id)
    )
    session.commit()
    if revoked is None:
        return False
    logger.info("event=invite_revoked invite=%s staff=%s", invite_id, username)
    return True


def open_invites(session: Session, now: datetime) -> Sequence[Invite]:
    return session.scalars(
        select(Invite)
        .where(Invite.state == InviteState.OPEN, Invite.expires_at > now)
        .order_by(Invite.expires_at)
    ).all()


def closed_invites(session: Session, now: datetime) -> Sequence[Invite]:
    """The invites used, revoked or expired in the last 30 days."""
    since = now - LISTED_AFTER_THE_END
    return session.scalars(
        select(Invite)
        .where(
            or_(
                Invite.used_at >= since,
                Invite.revoked_at >= since,
                (Invite.state == InviteState.OPEN)
                & (Invite.expires_at <= now)
                & (Invite.expires_at >= since),
            )
        )
        .order_by(Invite.created_at.desc())
    ).all()
