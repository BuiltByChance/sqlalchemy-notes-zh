"""Run with python -m examples.orm_session."""

from sqlalchemy import String, create_engine, func, inspect, select
from sqlalchemy.exc import IntegrityError, PendingRollbackError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class Ticket(Base):
    __tablename__ = "ticket"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    status: Mapped[str] = mapped_column(String(16))
    owner: Mapped[str | None]


def create_ticket(sessions: sessionmaker[Session]) -> int:
    ticket = Ticket(code="T-1", status="open")
    assert inspect(ticket).transient
    with sessions() as session:
        session.add(ticket)
        assert inspect(ticket).pending
        session.flush()
        ticket_id = ticket.id
        assert inspect(ticket).persistent and ticket_id is not None
        assert session.get(Ticket, ticket_id) is ticket
        session.commit()
        assert "status" in inspect(ticket).expired_attributes
        assert ticket.status == "open"  # Access reloads the expired attribute.
        assert "status" not in inspect(ticket).expired_attributes
        session.expire(ticket, ["status"])
        assert "status" in inspect(ticket).expired_attributes
        session.refresh(ticket, ["status"])
        assert "status" not in inspect(ticket).expired_attributes
    assert inspect(ticket).detached
    print("states: transient -> pending -> persistent -> detached; expired after commit")
    return ticket_id


def query_and_update(sessions: sessionmaker[Session], ticket_id: int) -> None:
    with sessions.begin() as session:
        ticket = session.get(Ticket, ticket_id)
        assert ticket is not None
        by_code = session.scalars(select(Ticket).where(Ticket.code == "T-1")).one()
        assert ticket is by_code
        ticket.status = "assigned"
        ticket.owner = "lin"
        assert ticket in session.dirty
        columns = select(Ticket.code, Ticket.status, Ticket.owner).where(Ticket.id == ticket_id)
        # The ORM query autoflushes the UPDATE within the current transaction.
        row = session.execute(columns).one()
        assert tuple(row) == ("T-1", "assigned", "lin")
        assert ticket not in session.dirty
    print("projection:", row.code, row.status, row.owner)


def rollback_update(sessions: sessionmaker[Session], ticket_id: int) -> None:
    with sessions() as session:
        ticket = session.get(Ticket, ticket_id)
        assert ticket is not None
        ticket.status = "closed"
        session.flush()
        status = select(Ticket.status).where(Ticket.id == ticket_id)
        assert session.scalar(status) == "closed"
        session.rollback()
        assert ticket.status == "assigned"
    print("rollback: closed -> assigned")


def recover_from_duplicate(sessions: sessionmaker[Session]) -> None:
    with sessions() as session:
        session.add(Ticket(code="T-1", status="duplicate"))
        try:
            session.flush()
        except IntegrityError:
            assert not session.is_active
        else:
            raise AssertionError("duplicate code should fail at flush")

        count = select(func.count()).select_from(Ticket)
        try:
            session.scalar(count)
        except PendingRollbackError:
            session.rollback()
        else:
            raise AssertionError("explicit rollback should be required")

        with session.begin():
            session.add(Ticket(code="T-2", status="open"))
            with session.no_autoflush:
                assert session.scalar(count) == 1
            assert session.scalar(count) == 2
    print("duplicate: IntegrityError -> PendingRollbackError -> rollback; T-2 saved")


def delete_ticket(sessions: sessionmaker[Session], ticket_id: int) -> None:
    with sessions.begin() as session:
        ticket = session.get(Ticket, ticket_id)
        assert ticket is not None
        session.delete(ticket)
        assert ticket in session.deleted
        session.flush()
        assert inspect(ticket).deleted
    assert inspect(ticket).detached
    with sessions() as session:
        assert session.get(Ticket, ticket_id) is None
        assert session.scalars(select(Ticket.code)).all() == ["T-2"]
    print("after delete: T-2")


def main() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    try:
        Base.metadata.create_all(engine)
        columns = {c["name"]: c for c in inspect(engine).get_columns("ticket")}
        assert columns["id"]["primary_key"]
        assert columns["owner"]["nullable"] and not columns["code"]["nullable"]
        sessions = sessionmaker(engine)
        ticket_id = create_ticket(sessions)
        query_and_update(sessions, ticket_id)
        rollback_update(sessions, ticket_id)
        recover_from_duplicate(sessions)
        delete_ticket(sessions, ticket_id)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
