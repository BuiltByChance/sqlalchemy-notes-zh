"""Give all tickets a non-null status, including existing tickets."""

from alembic import op
import sqlalchemy as sa

revision = "v2"
down_revision = "v1"


def upgrade() -> None:
    op.add_column(
        "ticket",
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
    )


def downgrade() -> None:
    with op.batch_alter_table("ticket") as batch:
        batch.drop_column("status")
