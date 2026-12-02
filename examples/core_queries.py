"""用工单表复习 JOIN、聚合、子查询和游标分页。运行 python -m examples.core_queries。"""

from sqlalchemy import (
    Column,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    and_,
    create_engine,
    event,
    func,
    insert,
    or_,
    select,
)
from sqlalchemy.exc import IntegrityError


def enable_foreign_keys(dbapi_connection, connection_record):
    previous = dbapi_connection.autocommit
    dbapi_connection.autocommit = True
    try:
        dbapi_connection.execute("PRAGMA foreign_keys=ON").close()
    finally:
        dbapi_connection.autocommit = previous


def create_fixture(engine):
    metadata = MetaData()
    team = Table(
        "team", metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String(20), nullable=False),
    )
    ticket = Table(
        "ticket", metadata,
        Column("id", Integer, primary_key=True),
        Column("team_id", ForeignKey("team.id"), nullable=False),
        Column("priority", Integer, nullable=False),
        Column("state", String(10), nullable=False),
    )
    metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(insert(team), [
            {"id": 1, "name": "api"}, {"id": 2, "name": "data"},
            {"id": 3, "name": "ops"}, {"id": 4, "name": "web"},
        ])
        conn.execute(insert(ticket), [
            {"id": 101, "team_id": 1, "priority": 3, "state": "open"},
            {"id": 102, "team_id": 1, "priority": 2, "state": "open"},
            {"id": 103, "team_id": 1, "priority": 2, "state": "closed"},
            {"id": 104, "team_id": 2, "priority": 3, "state": "open"},
            {"id": 105, "team_id": 2, "priority": 1, "state": "closed"},
            {"id": 106, "team_id": 4, "priority": 3, "state": "closed"},
        ])
    return team, ticket


def check_foreign_key(engine, ticket):
    try:
        with engine.begin() as conn:
            conn.execute(insert(ticket).values(id=900, team_id=999, priority=1, state="open"))
    except IntegrityError as error:
        assert error.orig.sqlite_errorname == "SQLITE_CONSTRAINT_FOREIGNKEY"
    else:
        raise AssertionError("预期不存在的团队触发外键错误")

    with engine.connect() as conn:
        assert conn.execute(select(ticket.c.id).where(ticket.c.id == 900)).one_or_none() is None


def team_reports(conn, team, ticket):
    active = ticket.c.state == "open"
    active_tickets = (
        select(ticket.c.id, team.c.name)
        .join_from(ticket, team)
        .where(active, ticket.c.priority.in_([2, 3]))
        .order_by(ticket.c.id)
    )
    assert conn.execute(active_tickets).all() == [(101, "api"), (102, "api"), (104, "data")]

    open_count = func.count(ticket.c.id)
    counts = (
        select(team.c.name, open_count.label("n"))
        .select_from(team.outerjoin(ticket, and_(team.c.id == ticket.c.team_id, active)))
        .group_by(team.c.id, team.c.name)
        .order_by(team.c.id)
    )
    assert conn.execute(counts).all() == [("api", 2), ("data", 1), ("ops", 0), ("web", 0)]
    assert conn.execute(counts.having(open_count >= 2)).one() == ("api", 2)
    assert conn.execute(counts.where(active)).all() == [("api", 2), ("data", 1)]

    totals = (
        select(ticket.c.team_id, func.count().label("n"))
        .group_by(ticket.c.team_id)
        .subquery("totals")
    )
    busiest = (
        select(team.c.name, totals.c.n)
        .join_from(team, totals, team.c.id == totals.c.team_id)
        .order_by(totals.c.n.desc(), team.c.id)
        .limit(1)
    )
    assert conn.execute(busiest).one() == ("api", 3)

    has_open = select(ticket.c.id).where(ticket.c.team_id == team.c.id, active).exists()
    no_open = select(team.c.name).where(~has_open).order_by(team.c.id)
    assert conn.execute(no_open).scalars().all() == ["ops", "web"]


def pages(conn, ticket):
    base = select(ticket.c.id, ticket.c.priority).order_by(ticket.c.priority.desc(), ticket.c.id)
    page_one = conn.execute(base.limit(2)).all()
    assert [row.id for row in page_one] == [101, 104]
    last = page_one[-1]
    after_last = or_(
        ticket.c.priority < last.priority,
        and_(ticket.c.priority == last.priority, ticket.c.id > last.id),
    )
    assert conn.execute(base.where(after_last).limit(2)).scalars().all() == [106, 102]
    assert conn.execute(base.offset(2).limit(2)).scalars().all() == [106, 102]

    # 模拟两次读取之间新增一张排在首页之前的工单。
    conn.execute(insert(ticket).values(id=107, team_id=1, priority=4, state="open"))
    assert conn.execute(base.offset(2).limit(2)).scalars().all() == [104, 106]
    assert conn.execute(base.where(after_last).limit(2)).scalars().all() == [106, 102]


def main():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    event.listen(engine, "connect", enable_foreign_keys)
    team, ticket = create_fixture(engine)
    check_foreign_key(engine, ticket)
    with engine.begin() as conn:
        team_reports(conn, team, ticket)
        pages(conn, ticket)
    engine.dispose()
    print("core_queries OK | open counts = [2, 1, 0, 0] | next IDs = [106, 102]")


if __name__ == "__main__":
    main()
