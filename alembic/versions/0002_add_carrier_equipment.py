"""Add equipment to carriers for matching ready fleet data."""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "carriers",
        sa.Column(
            "equipment",
            sa.String(),
            server_default='["dry_van"]',
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("carriers", "equipment")
