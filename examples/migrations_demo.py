"""Run with python -m examples.migrations_demo."""

from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import produce_migrations
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations.ops import AddColumnOp


def target_schema() -> sa.MetaData:
    metadata = sa.MetaData()
    sa.Table(
        "ticket",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("subject", sa.String(80), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
    )
    return metadata


def column_names(conn: sa.Connection) -> list[str]:
    return [col["name"] for col in sa.inspect(conn).get_columns("ticket")]


def main() -> None:
    directory = Path(__file__).resolve().with_name("migration_lab")
    cfg = Config()
    cfg.set_main_option("script_location", str(directory).replace("%", "%%"))
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            context = MigrationContext.configure(conn)
            assert context.get_current_revision() is None
            command.upgrade(cfg, "v1")
            assert context.get_current_revision() == "v1"
            assert column_names(conn) == ["id", "subject"]
            conn.execute(sa.text("INSERT INTO ticket (id, subject) VALUES (1, 'login')"))
            print("v1: id, subject; ticket 1=login")

            metadata = target_schema()
            candidate = produce_migrations(context, metadata)
            (table_changes,) = candidate.upgrade_ops.ops
            (addition,) = table_changes.ops
            assert isinstance(addition, AddColumnOp)
            assert (addition.table_name, addition.column.name) == ("ticket", "status")
            assert column_names(conn) == ["id", "subject"]
            print("candidate: add ticket.status")

            command.upgrade(cfg, "head")
            assert context.get_current_revision() == "v2"
            assert column_names(conn) == ["id", "subject", "status"]
            assert produce_migrations(context, metadata).upgrade_ops.is_empty()
            row = conn.execute(sa.text("SELECT subject, status FROM ticket WHERE id = 1")).one()
            assert tuple(row) == ("login", "queued")
            print("v2: id, subject, status; ticket 1=login/queued")
            conn.execute(sa.text("INSERT INTO ticket (id, subject) VALUES (2, 'report')"))
            assert conn.scalar(sa.text("SELECT status FROM ticket WHERE id = 2")) == "queued"

            conn.execute(sa.text("UPDATE ticket SET status = 'closed' WHERE id = 1"))
            command.downgrade(cfg, "v1")
            assert context.get_current_revision() == "v1"
            assert column_names(conn) == ["id", "subject"]
            assert conn.scalar(sa.text("SELECT subject FROM ticket WHERE id = 1")) == "login"
            print("downgrade v1: id, subject; ticket 1=login")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
