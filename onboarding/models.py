"""The tables of the service."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, Enum, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from onboarding.database import Base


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
