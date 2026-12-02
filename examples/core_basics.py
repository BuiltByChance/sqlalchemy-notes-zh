"""连接、表结构、事务和结果形状。运行 python -m examples.core_basics。"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    delete,
    event,
    func,
    insert,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.exc import IntegrityError, MultipleResultsFound


def stock_schema():
    metadata = MetaData()
    stock = Table(
        "stock",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("sku", String(40), nullable=False, unique=True),
        Column("qty", Integer, nullable=False, server_default=text("0")),
        CheckConstraint("qty >= 0", name="ck_stock_qty"),
    )
    Index("ix_stock_qty", stock.c.qty)
    return metadata, stock


def main():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    connections_opened = 0

    @event.listens_for(engine, "connect")
    def record_connection(dbapi_connection, connection_record):
        nonlocal connections_opened
        connections_opened += 1

    metadata, stock = stock_schema()
    assert connections_opened == 0
    metadata.create_all(engine)
    assert connections_opened == 1

    inspector = inspect(engine)
    assert inspector.get_pk_constraint("stock")["constrained_columns"] == ["id"]
    assert [index["name"] for index in inspector.get_indexes("stock")] == ["ix_stock_qty"]
    reflected = Table("stock", MetaData(), autoload_with=engine)
    assert list(reflected.c.keys()) == ["id", "sku", "qty"]

    with engine.begin() as conn:
        conn.execute(insert(stock), [{"sku": "A", "qty": 5}, {"sku": "B", "qty": 2}])
        conn.execute(insert(stock).values(sku="O'Reilly"))

    # 两次写入属于同一个事务。第二次违反唯一约束时，第一次也回滚。
    try:
        with engine.begin() as conn:
            conn.execute(update(stock).where(stock.c.sku == "A").values(qty=0))
            conn.execute(insert(stock).values(sku="B"))
    except IntegrityError:
        pass
    else:
        raise AssertionError("预期重复 SKU 违反唯一约束")

    lookup = text("SELECT qty FROM stock WHERE sku = :sku")
    with engine.connect() as conn:
        assert not conn.in_transaction()
        assert conn.execute(lookup, {"sku": "A"}).scalar_one() == 5
        assert conn.in_transaction()
        assert conn.execute(lookup, {"sku": "O'Reilly"}).scalar_one() == 0
        conn.execute(update(stock).where(stock.c.sku == "A").values(qty=stock.c.qty - 2))
        conn.commit()
        assert not conn.in_transaction()
        conn.execute(delete(stock).where(stock.c.sku == "A"))
        # 退出 connect() 时，这次尚未提交的 DELETE 会回滚。

    try:
        with engine.begin() as conn:
            conn.execute(update(stock).where(stock.c.sku == "A").values(qty=-1))
    except IntegrityError:
        pass
    else:
        raise AssertionError("预期负库存违反 CHECK 约束")

    with engine.begin() as conn:
        conn.execute(delete(stock).where(stock.c.sku == "B"))

    with engine.connect() as conn:
        stock_list = select(stock.c.sku, stock.c.qty).order_by(stock.c.sku)
        assert [tuple(row) for row in conn.execute(stock_list)] == [("A", 3), ("O'Reilly", 0)]
        rows = conn.execute(stock_list).mappings().all()
        assert [(row["sku"], row["qty"]) for row in rows] == [("A", 3), ("O'Reilly", 0)]
        assert conn.execute(stock_list).scalars().all() == ["A", "O'Reilly"]
        assert conn.execute(select(func.count()).select_from(stock)).scalar_one() == 2
        assert conn.execute(lookup, {"sku": "missing"}).scalar_one_or_none() is None
        try:
            conn.execute(stock_list).one()
        except MultipleResultsFound:
            pass
        else:
            raise AssertionError("预期两行数据无法用 one() 读取")

    engine.dispose()
    print("core_basics OK | stock = [('A', 3), (\"O'Reilly\", 0)]")


if __name__ == "__main__":
    main()
