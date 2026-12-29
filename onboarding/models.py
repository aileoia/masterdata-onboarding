"""The tables of the service."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from onboarding.database import Base
from onboarding.i18n import Language


def text_enum(enumeration: type[StrEnum], name: str) -> Enum:
    """Store the values of an enumeration as text, checked by the database."""
    return Enum(
        enumeration,
        name=name,
        native_enum=False,
        create_constraint=True,
        values_callable=lambda members: [member.value for member in members],
    )


class InviteState(StrEnum):
    # An open invite past its end counts as expired; that is never stored.
    OPEN = "open"
    USED = "used"
    REVOKED = "revoked"


class Invite(Base):
    __tablename__ = "invites"
    __table_args__ = (
        CheckConstraint("length(token_sha256) = 64", name="token_sha256_length"),
        Index("invites_state_expires_at", "state", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    token_sha256: Mapped[str] = mapped_column(String, unique=True)
    label: Mapped[str] = mapped_column(String(100), default="")
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    state: Mapped[InviteState] = mapped_column(text_enum(InviteState, "invite_state"))
    used_at: Mapped[datetime | None]
    revoked_by: Mapped[str | None]
    revoked_at: Mapped[datetime | None]


class ApplicationState(StrEnum):
    SUBMITTED = "submitted"
    APPROVAL_FAILED = "approval_failed"
    APPROVED = "approved"
    REJECTED = "rejected"


class WelcomeMailOutcome(StrEnum):
    SENT = "sent"
    FAILED = "failed"
    NO_LOGIN = "no_login"


class Application(Base):
    __tablename__ = "applications"

    # Part of the key of every record that the approval creates.
    id: Mapped[str] = mapped_column(String, primary_key=True)
    invite_id: Mapped[str] = mapped_column(ForeignKey("invites.id"), unique=True)
    submitted_at: Mapped[datetime]
    language: Mapped[Language] = mapped_column(
        text_enum(Language, "application_language")
    )
    state: Mapped[ApplicationState] = mapped_column(
        text_enum(ApplicationState, "application_state")
    )
    # The checked form as JSON; gone once the application is decided.
    payload: Mapped[str | None]
    # The staff's values as JSON, from the first record written to the decision.
    review: Mapped[str | None]
    # The record a failed approval stopped at, and the class of the error.
    failure: Mapped[str | None]
    decided_by: Mapped[str | None]
    decided_at: Mapped[datetime | None]
    # JSON: the created records by their keys.
    created_keys: Mapped[str | None]
    # JSON: the outcome of the welcome mail, by the number of the guardian.
    welcome_mail: Mapped[str | None]
