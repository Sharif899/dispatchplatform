"""Add driver link on users, idempotency key on loads, accepted time on assignments.

SQLite cannot add a foreign key with a plain ALTER, so the users
change runs in batch mode, which recreates the table on SQLite and
issues plain ALTERs on Postgres. The idempotency key is guarded by
a unique index, which SQLite supports and which enforces the same
rule as a unique constraint.
"""

import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users", recreate="auto") as batch_op:
        batch_op.add_column(sa.Column("driver_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_users_driver_id", "drivers", ["driver_id"], ["id"]
        )
    op.add_column(
        "loads",
        sa.Column("idempotency_key", sa.String(), nullable=True),
    )
    op.create_index(
        "uq_loads_idempotency_key", "loads", ["idempotency_key"], unique=True
    )
    op.add_column(
        "assignments",
        sa.Column("accepted_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("assignments", "accepted_at")
    op.drop_index("uq_loads_idempotency_key", table_name="loads")
    op.drop_column("loads", "idempotency_key")
    with op.batch_alter_table("users", recreate="auto") as batch_op:
        batch_op.drop_constraint("fk_users_driver_id", type_="foreignkey")
        batch_op.drop_column("driver_id")
