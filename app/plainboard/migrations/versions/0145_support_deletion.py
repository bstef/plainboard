"""Deleting single support conversations: support_erasures, support_requests.traces, support_agents.deleted_counts"""

import sqlalchemy as sa
from alembic import op

revision = "0145"
down_revision = "0144"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "support_erasures",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("runner_id", sa.Integer(), sa.ForeignKey("runners.id", ondelete="CASCADE")),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("session_id", sa.String(200), nullable=False),
        sa.Column("turn", sa.String(40), nullable=False),
        sa.Column("manager_run_id", sa.Integer()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    with op.batch_alter_table("support_requests") as batch:
        batch.add_column(sa.Column("traces", sa.JSON()))
    with op.batch_alter_table("support_agents") as batch:
        batch.add_column(sa.Column("deleted_counts", sa.JSON()))


def downgrade() -> None:
    with op.batch_alter_table("support_agents") as batch:
        batch.drop_column("deleted_counts")
    with op.batch_alter_table("support_requests") as batch:
        batch.drop_column("traces")
    op.drop_table("support_erasures")
