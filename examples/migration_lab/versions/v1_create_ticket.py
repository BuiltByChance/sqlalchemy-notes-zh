"""Create the ticket table."""

from alembic import op
import sqlalchemy as sa

revision = "v1"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "ticket",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("subject", sa.String(80), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ticket")
