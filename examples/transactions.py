"""库存预留、保存点、版本冲突与连接池。运行 python -m examples.transactions。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import CheckConstraint, URL, create_engine, select, update
from sqlalchemy.exc import IntegrityError, TimeoutError as PoolTimeout
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import QueuePool


class Base(DeclarativeBase):
    pass


class Stock(Base):
    __tablename__ = "stock"
    __table_args__ = (CheckConstraint("remaining >= 0"),)
    sku: Mapped[str] = mapped_column(primary_key=True)
    remaining: Mapped[int]


class Reservation(Base):
    __tablename__ = "reservation"
    request_key: Mapped[str] = mapped_column(primary_key=True)
    quantity: Mapped[int]


class Draft(Base):
    __tablename__ = "draft"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    version: Mapped[int] = mapped_column(nullable=False)
    __mapper_args__ = {"version_id_col": version}


class OutOfStock(Exception):
    pass


def reserve(session: Session, key: str, quantity: int) -> None:
    """预留本例唯一的商品 TEA，由调用方决定何时提交。"""
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    stmt = (
        update(Stock)
        .where(Stock.sku == "TEA", Stock.remaining >= quantity)
        .values(remaining=Stock.remaining - quantity)
        .returning(Stock.remaining)
    )
    if session.execute(stmt).scalar_one_or_none() is None:
        raise OutOfStock
    session.add(Reservation(request_key=key, quantity=quantity))
    session.flush()


def stock_snapshot(sessions):
    with sessions() as session:
        remaining = session.scalars(select(Stock.remaining)).one()
        keys = session.scalars(select(Reservation.request_key).order_by(Reservation.request_key))
        return remaining, list(keys)


def atomic_requests(sessions):
    with sessions.begin() as session:
        reserve(session, "A", 2)

    try:
        with sessions.begin() as session:
            reserve(session, "A", 1)
    except IntegrityError as exc:
        assert exc.orig.sqlite_errorname == "SQLITE_CONSTRAINT_PRIMARYKEY"
    else:
        raise AssertionError("重复的请求编号应触发主键冲突")

    try:
        with sessions.begin() as session:
            reserve(session, "X", 4)
    except OutOfStock:
        pass
    else:
        raise AssertionError("库存不足时应拒绝预留")

    assert stock_snapshot(sessions) == (3, ["A"])
    print("atomic: remaining=3 keys=A")


def import_with_savepoints(sessions):
    skipped = []
    with sessions.begin() as session:
        for key in ("B", "A", "C"):
            try:
                with session.begin_nested():
                    reserve(session, key, 1)
            except IntegrityError as exc:
                if exc.orig.sqlite_errorname != "SQLITE_CONSTRAINT_PRIMARYKEY":
                    raise
                skipped.append(key)
    assert skipped == ["A"]
    assert stock_snapshot(sessions) == (1, ["A", "B", "C"])
    print("savepoint: skipped=A remaining=1 keys=A,B,C")


def test_transaction(engine, sessions):
    with engine.connect() as conn:
        outer = conn.begin()
        try:
            with Session(bind=conn, join_transaction_mode="create_savepoint") as session:
                reserve(session, "D", 1)
                session.commit()
                assert session.get(Reservation, "D").quantity == 1
        finally:
            outer.rollback()
    assert stock_snapshot(sessions) == (1, ["A", "B", "C"])
    print("test isolation: D visible after session.commit, absent after outer rollback")


def stale_edit(sessions):
    # 保留一次编辑请求之前读到的版本。读事务结束后才模拟第二个请求。
    with sessions(expire_on_commit=False) as editor:
        with editor.begin():
            draft = editor.get(Draft, 1)
            assert draft.version == 1

        with sessions.begin() as publisher:
            publisher.get(Draft, 1).title = "published"

        try:
            with editor.begin():
                draft.title = "old edit"
        except StaleDataError:
            pass
        else:
            raise AssertionError("旧版本的写入应失败")

    with sessions() as session:
        assert session.execute(select(Draft.title, Draft.version)).one() == ("published", 2)
    print("optimistic lock: stale edit rejected, title=published version=2")


def pool_capacity(engine):
    with engine.connect():
        try:
            with engine.connect():
                raise AssertionError("池容量为 1 时不能同时借出两条连接")
        except PoolTimeout:
            pass
    with engine.connect() as conn:
        assert conn.scalar(select(1)) == 1
    print("pool: second checkout timed out, next checkout succeeded")


def main():
    with TemporaryDirectory() as directory:
        url = URL.create("sqlite+pysqlite", database=str(Path(directory) / "shop.db"))
        engine = create_engine(
            url, connect_args={"autocommit": False},
            poolclass=QueuePool, pool_size=1, max_overflow=0, pool_timeout=0.05,
        )
        try:
            Base.metadata.create_all(engine)
            sessions = sessionmaker(engine)
            with sessions.begin() as session:
                session.add_all([Stock(sku="TEA", remaining=5), Draft(id=1, title="new")])
            atomic_requests(sessions)
            import_with_savepoints(sessions)
            test_transaction(engine, sessions)
            stale_edit(sessions)
            pool_capacity(engine)
        finally:
            engine.dispose()


if __name__ == "__main__":
    main()
