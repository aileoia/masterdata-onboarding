"""Applications: stored once per invite."""

import logging
import secrets
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import update
from sqlalchemy.orm import Session

from onboarding.forms import ApplicationForm
from onboarding.i18n import Language
from onboarding.invites import token_hash
from onboarding.models import Application, ApplicationState, Invite, InviteState

ID_BYTES: int = 6

logger: logging.Logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StoredApplication:
    id: str
    invite_label: str


def new_application_id(session: Session) -> str:
    while True:
        created = secrets.token_hex(ID_BYTES)
        if session.get(Application, created) is None:
            return created


def store_application(
    session: Session,
    token: str,
    form: ApplicationForm,
    language: Language,
    now: datetime,
) -> StoredApplication | None:
    """Use up the invite and store the form, or None when it is not open."""
    # The first statement of the transaction, so it takes the write lock: of
    # two submissions at the same moment, the second finds the invite used.
    invite = session.execute(
        update(Invite)
        .where(
            Invite.token_sha256 == token_hash(token),
            Invite.state == InviteState.OPEN,
            Invite.expires_at > now,
        )
        .values(state=InviteState.USED, used_at=now)
        .returning(Invite.id, Invite.label)
    ).one_or_none()
    if invite is None:
        session.rollback()
        return None
    application = Application(
        id=new_application_id(session),
        invite_id=invite.id,
        submitted_at=now,
        language=language,
        state=ApplicationState.SUBMITTED,
        payload=form.model_dump_json(),
    )
    session.add(application)
    session.commit()
    logger.info(
        "event=application_submitted application=%s invite=%s",
        application.id,
        invite.id,
    )
    return StoredApplication(application.id, invite.label)
