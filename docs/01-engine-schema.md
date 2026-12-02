# 01 · 从连接到提交：用库存表读懂 Core

一次库存扣减会经过三个对象。`Engine` 管理方言与连接池，`Connection` 执行 SQL 并持有当前事务，`Result` 负责读取这次执行返回的数据。沿着同一张库存表看一遍，就能解释“更新成功、查回来却没变”这类问题。[官方连接与事务教程](https://docs.sqlalchemy.org/en/21/tutorial/dbapi_transactions.html)

在项目根目录运行。示例会新建内存数据库、执行以下各节的断言，最后输出库存快照。[完整代码](../examples/core_basics.py)

```sh
python -m examples.core_basics
```

```text
core_basics OK | stock = [('A', 3), ("O'Reilly", 0)]
```

## 创建 Engine 时，数据库连接开了吗？

```python
engine = create_engine("sqlite+pysqlite:///:memory:")
metadata, stock = stock_schema()
metadata.create_all(engine)
```

URL 中的 `sqlite` 选择数据库方言，`pysqlite` 选择 Python 驱动，`:memory:` 指向连接自己的内存数据库。服务进程通常为同一数据库配置复用一个 `Engine`，在需要读写时才借出连接。示例监听物理连接的 `connect` 事件，验证定义引擎和表后计数仍为 0，执行 `create_all` 后变为 1。实验中的内存数据由同一线程内复用的 SQLite 连接持有。[官方 Engine 教程](https://docs.sqlalchemy.org/en/21/tutorial/engine.html) · [SQLite 连接池行为](https://docs.sqlalchemy.org/en/21/dialects/sqlite.html#concurrency-threading-pooling-behavior)

## 表结构写在 Python 里，如何核对数据库里的实物？

`MetaData` 收集表定义，`Table.c` 暴露可参与 SQL 运算的列。库存表在数据库中有三条写入规则：SKU 必填且唯一，数量必填且非负，省略数量时数据库填 0。普通索引 `ix_stock_qty` 可用于按数量检索，实际是否使用由数据库选择。[官方元数据教程](https://docs.sqlalchemy.org/en/21/tutorial/metadata.html) · [约束与索引](https://docs.sqlalchemy.org/en/21/core/constraints.html)

```python
Column("sku", String(40), nullable=False, unique=True)
Column("qty", Integer, nullable=False, server_default=text("0"))
CheckConstraint("qty >= 0", name="ck_stock_qty")
# 在 Table 定义完成后建立索引
Index("ix_stock_qty", stock.c.qty)
```

`metadata.create_all(engine)` 默认检查表是否存在然后建表。要核对部署后的结构，用 `inspect(engine).get_indexes("stock")` 查询索引，或把已有表反射为新的 `Table`。示例读回主键 `id`、索引 `ix_stock_qty` 和列名 `["id", "sku", "qty"]`。对已有表改列需要执行迁移。[官方表反射教程](https://docs.sqlalchemy.org/en/21/tutorial/metadata.html#table-reflection)

## 扣减库存时，哪一步让数据持久化？

`engine.begin()` 的代码块划定一次提交边界。正常退出时提交，异常向外传播时回滚。两条写入必须同时成功的业务，可以把它们放进同一个块，把异常处理放到块外。一次性写入多条同形记录时，把一组字典传给 `execute(insert(table), rows)` 即可。[事务提交方式](https://docs.sqlalchemy.org/en/21/tutorial/dbapi_transactions.html#committing-changes) · [批量 INSERT](https://docs.sqlalchemy.org/en/21/tutorial/data_insert.html)

```python
# 初始库存 A=5，B=2。第二条语句会重复插入 B。
try:
    with engine.begin() as conn:
        conn.execute(update(stock).where(stock.c.sku == "A").values(qty=0))
        conn.execute(insert(stock).values(sku="B"))
except IntegrityError:
    pass  # 本实验特意触发错误；退出事务后再核对 A 的库存
```

再次查询 A，得到 **5**。对普通 `engine.connect()`，第一条语句会触发 SQLAlchemy 的 autobegin，用 `conn.in_transaction()` 可以观察。显式调用 `conn.commit()` 后，下一个操作会开启新的事务。若让含未提交修改的连接退出 `with`，其未完成事务会回滚。SQLite 驱动实际发出 `BEGIN` 的时机取决于其事务模式。[官方 Connection 事务模型](https://docs.sqlalchemy.org/en/21/core/connections.html#using-transactions) · [SQLite 事务控制](https://docs.sqlalchemy.org/en/21/dialects/sqlite.html#transactions-with-sqlite-and-the-sqlite3-driver)

| 在示例中执行的操作 | 随后可观察到的结果 |
| --- | --- |
| 在 `begin()` 中批量插入 A、B，再插入仅提供 SKU 的 `O'Reilly` | 数量依次为 5、2、0 |
| `UPDATE ... SET qty = qty - 2 WHERE sku = 'A'` 后调用 `commit()` | A 的库存变为 3 |
| 在同一条连接上删除 A，随后直接离开 `connect()` | 后续查询仍能读到 A |
| 尝试把 A 更新为 −1 | 数据库拒绝，抛出 `IntegrityError` |
| 在 `begin()` 中删除 B | 正常退出后，表中只剩 A 和 `O'Reilly` |

更新表达式 `.values(qty=stock.c.qty - 2)` 让数据库在执行语句时计算新值。`update()` 和 `delete()` 的 `where()` 决定影响范围，本例使用唯一的 SKU 指定目标行。[官方 UPDATE 与 DELETE 教程](https://docs.sqlalchemy.org/en/21/tutorial/data_update.html)

## 接口收到带引号的 SKU，该怎样查询？

```python
lookup = text("SELECT qty FROM stock WHERE sku = :sku")
with engine.connect() as conn:
    qty = conn.execute(lookup, {"sku": "O'Reilly"}).scalar_one()
    assert qty == 0
```

把 SQL 文本和参数值分开传，让驱动处理字符串中的引号。使用表达式 `stock.c.sku == value` 时，SQLAlchemy 通常会自动为值生成绑定参数。参数可用于值，API 允许客户端指定排序列时，可以将允许的字段名映射到相应列对象。[官方绑定参数说明](https://docs.sqlalchemy.org/en/21/tutorial/dbapi_transactions.html#sending-parameters)

## 调用方需要行、字段映射，还是单值？

示例对 `select(stock.c.sku, stock.c.qty).order_by(stock.c.sku)` **分别执行**下列读取方式。迭代结果会消费行，需要另一种表示时重新执行语句。[官方 Result API](https://docs.sqlalchemy.org/en/21/core/connections.html#sqlalchemy.engine.Result)

| 调用 | 示例中读到什么 | 适合的返回约定 |
| --- | --- | --- |
| `conn.execute(stmt)` 后逐行迭代 | 首行可解包为 `("A", 3)` | 按列顺序消费数据 |
| `conn.execute(stmt).mappings().all()` | 首行可用 `row["qty"]` 读取 3 | 按字段名构造响应 |
| `conn.execute(stmt).scalars().all()` | `["A", "O'Reilly"]` | 只取每行第一列 |
| `.scalar_one()` | 对 `SELECT count(*) FROM stock` 返回 2 | 必须恰好一行，取首列 |
| `.scalar_one_or_none()` | 查不存在的 SKU 返回 `None` | 允许零行，出现多行仍报错 |
| `.one()` | 对两行库存抛出 `MultipleResultsFound` | 必须恰好一行，保留整行 |

## 合上笔记自测

1. 在失败事务里已经执行了将 A 清零的 SQL，为什么下次查询还是 5？
2. 在删除 A 后立即调用 `conn.commit()`，再按原脚本执行，最后还能看到 A 吗？
3. 接口承诺按唯一 SKU 查一个数量或返回空，怎样让重复行暴露出来？

**核对**　1. 清零和插入重复 SKU 属于同一事务，异常退出时一起回滚。2. A 会被删除；后续更新 A 将匹配零行，脚本中预期负数触发异常的断言也会失败。3. 对单列查询调用 `scalar_one_or_none()`，并在数据库保留 SKU 唯一约束。

[返回复习目录](../README.md) · [下一章 · 筛选、分组与游标分页](02-core-queries.md)
