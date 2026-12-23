"""add run tokens and statuses

Revision ID: b4c1d7e20f36
Revises: ffd3af9f5dbc
Create Date: 2026-12-23 22:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4c1d7e20f36"
down_revision: str | Sequence[str] | None = "ffd3af9f5dbc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Nullable without a default first, so existing rows are backfilled
    # instead of getting the time of the migration.
    op.add_column("traces", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE traces SET created_at = started_at")
    op.alter_column("traces", "created_at", nullable=False, server_default=sa.text("now()"))

    op.add_column("traces", sa.Column("token_hash", sa.Text(), nullable=True))
    op.add_column(
        "traces", sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_unique_constraint("uq_traces_token_hash", "traces", ["token_hash"])

    op.alter_column("traces", "started_at", nullable=True, server_default=None)

    op.drop_constraint("ck_traces_status", "traces", type_="check")
    op.create_check_constraint(
        "ck_traces_status",
        "traces",
        "status IN ('pending', 'running', 'completed', 'failed', 'no_report', 'expired')",
    )


def downgrade() -> None:
    """Downgrade schema.

    Keeps every row, but the new statuses are mapped to the closest old ones
    and tokens and creation times are lost.
    """
    op.execute("UPDATE traces SET started_at = created_at WHERE started_at IS NULL")
    op.execute("UPDATE traces SET status = 'running' WHERE status = 'pending'")
    op.execute("UPDATE traces SET status = 'failed' WHERE status IN ('no_report', 'expired')")

    op.drop_constraint("ck_traces_status", "traces", type_="check")
    op.create_check_constraint(
        "ck_traces_status", "traces", "status IN ('running', 'completed', 'failed')"
    )

    op.alter_column("traces", "started_at", nullable=False, server_default=sa.text("now()"))

    op.drop_constraint("uq_traces_token_hash", "traces", type_="unique")
    op.drop_column("traces", "token_expires_at")
    op.drop_column("traces", "token_hash")
    op.drop_column("traces", "created_at")
