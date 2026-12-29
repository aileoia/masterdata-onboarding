"""The review and the decision of an application."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS: tuple[str, ...] = (
    "review",
    "failure",
    "decided_by",
    "created_keys",
    "welcome_mail",
)


def upgrade() -> None:
    for name in COLUMNS:
        op.add_column("applications", sa.Column(name, sa.String(), nullable=True))
    op.add_column(
        "applications",
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("applications") as table:
        for name in (*COLUMNS, "decided_at"):
            table.drop_column(name)
