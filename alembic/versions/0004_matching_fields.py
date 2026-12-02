"""Add matching fields: equipment and hazmat on loads, hours of
service on drivers, and the match attempts table.

Load columns and the driver hours column carry server defaults so
existing rows get sensible values. The match attempts table records
every auto match and override outcome for the match report.
"""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "loads",
        sa.Column(
            "equipment_required",
            sa.String(),
            server_default="dry_van",
            nullable=False,
        ),
    )
    op.add_column(
        "loads",
        sa.Column(
            "hazmat",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.add_column(
        "drivers",
        sa.Column(
            "hos_hours_remaining",
            sa.Float(),
            server_default="11.0",
            nullable=False,
        ),
    )
    op.create_table(
        "match_attempts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("load_id", sa.Integer(), nullable=False),
        sa.Column("carrier_id", sa.Integer(), nullable=True),
        sa.Column("truck_id", sa.Integer(), nullable=True),
        sa.Column("driver_id", sa.Integer(), nullable=True),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("matched", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["load_id"], ["loads.id"]),
        sa.ForeignKeyConstraint(["carrier_id"], ["carriers.id"]),
        sa.ForeignKeyConstraint(["truck_id"], ["trucks.id"]),
        sa.ForeignKeyConstraint(["driver_id"], ["drivers.id"]),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("match_attempts")
    op.drop_column("drivers", "hos_hours_remaining")
    op.drop_column("loads", "hazmat")
    op.drop_column("loads", "equipment_required")
