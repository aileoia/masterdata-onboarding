"""The applications of the families."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "applications",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("invite_id", sa.String(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("language", sa.String(length=2), nullable=False),
        sa.Column("state", sa.String(length=15), nullable=False),
        sa.Column("payload", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("invite_id"),
        sa.ForeignKeyConstraint(["invite_id"], ["invites.id"]),
        sa.CheckConstraint("language IN ('de', 'en')", name="application_language"),
        sa.CheckConstraint(
            "state IN ('submitted', 'approval_failed', 'approved', 'rejected')",
            name="application_state",
        ),
    )


def downgrade() -> None:
    op.drop_table("applications")
