"""Which agents get a secret, and which agent wrote an action or a dashboard's source: that one's secrets it gets."""

import sqlalchemy as sa
from alembic import op

revision = "0147"
down_revision = "0146"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("secrets") as batch:
        batch.add_column(sa.Column("all_agents", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch.add_column(sa.Column("agent_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    with op.batch_alter_table("actions") as batch:
        batch.add_column(sa.Column("writer_id", sa.Integer(), nullable=False, server_default="0"))
    op.execute("UPDATE actions SET writer_id = COALESCE(created_by_agent_id, agent_id, 0)")
    with op.batch_alter_table("dashboards") as batch:
        batch.add_column(sa.Column("source_writers", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))


def downgrade() -> None:
    with op.batch_alter_table("dashboards") as batch:
        batch.drop_column("source_writers")
    with op.batch_alter_table("actions") as batch:
        batch.drop_column("writer_id")
    with op.batch_alter_table("secrets") as batch:
        batch.drop_column("agent_ids")
        batch.drop_column("all_agents")
