# 06　异步接口里的数据库访问

一个看板详情接口要返回看板名称和卡片标题。读取 `board.cards` 看起来只是在访问 Python 属性，但它可能触发 SQL。本章把等待数据库的位置、事务边界和结果可用的时间分开验证。

在项目根目录运行。示例在临时目录创建 SQLite 文件，两个任务可以用各自的连接读同一个数据库。[完整示例](../examples/async_io.py)

```shell
python -m examples.async_io
```

```text
commit: API
unloaded cards: InvalidRequestError
loaded cards: API=[health, login], Ops=[backup]
```

## 选择驱动并建立异步连接

URL 中的 `sqlite` 选择数据库方言，`aiosqlite` 选择异步驱动。`aiosqlite` 在每个连接的后台线程执行 SQLite 调用，适合在本地复现异步 API。SQLAlchemy 的异步扩展还使用 `greenlet`。项目依赖中的 `SQLAlchemy[asyncio]` 会安装这个依赖。[异步扩展安装](https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html#asyncio-platform-installation-notes) · [SQLite 异步驱动](https://docs.sqlalchemy.org/en/21/dialects/sqlite.html#aiosqlite)

```python
url = URL.create("sqlite+aiosqlite", database=str(database))
engine = create_async_engine(url)
async with engine.begin() as conn:
    await conn.run_sync(Base.metadata.create_all)
```

`create_all` 接受同步 SQLAlchemy 连接。把可调用对象传给 `run_sync` 后，SQLAlchemy 会把相应连接作为参数传入，并适配其中的数据库操作。本例随后成功写入 `board` 和 `card` 两张表。`run_sync` 中直接执行的阻塞式文件或网络调用仍会占用事件循环线程。[AsyncConnection.run_sync](https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html#sqlalchemy.ext.asyncio.AsyncConnection.run_sync)

## 写入、提交与关闭

`async_sessionmaker` 配置可复用的会话工厂。`factory.begin()` 创建会话和事务，正常退出时提交，异常退出时回滚，随后关闭会话。`session.add_all()` 只登记对象；退出事务块时，flush 和 commit 才会完成这次写入。[async_sessionmaker.begin](https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html#sqlalchemy.ext.asyncio.async_sessionmaker.begin)

```python
factory = async_sessionmaker(engine, expire_on_commit=False)
async with factory.begin() as session:
    api = Board(name="API", cards=[Card(title="health"), Card(title="login")])
    session.add_all([api, Board(name="Ops", cards=[Card(title="backup")])])
assert inspect(api).detached and api.name == "API"
```

`expire_on_commit=False` 保留提交前已经加载的值，所以已脱离会话的 `api.name` 仍可读取，输出 `commit: API`。该值反映对象上次加载或写入的内容。需要数据库当前事务可见的值时，可在新会话按主键重新查询。本例让全部会话先退出，再在 `finally` 里执行 `await engine.dispose()`，在事件循环仍可运行时关闭池里的空闲连接。[提交后的属性访问](https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html#preventing-implicit-io-when-using-asyncsession) · [AsyncEngine.dispose](https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html#sqlalchemy.ext.asyncio.AsyncEngine.dispose)

## 让序列化只读取已加载的数据

本例把 `Board.cards` 映射为 `relationship(lazy="raise", order_by="Card.id")`。用新会话只取 `Board` 时，`"cards" in inspect(board).unloaded` 为真，访问 `board.cards` 立即抛出 `InvalidRequestError`。脚本捕获并核验这个预期错误。这样可以在接口测试中明确发现漏写了哪项加载计划。[阻止意外惰性加载](https://docs.sqlalchemy.org/en/21/orm/queryguide/relationships.html#preventing-unwanted-lazy-loads-using-raiseload)

详情查询知道会读取整个集合，可把 `selectinload` 写进查询。第一条 SELECT 取看板，第二条用父键取卡片。两条 SQL 的 I/O 都发生在可等待的查询调用中。会话关闭后，用普通列表推导生成响应仍能得到 `["health", "login"]`。[异步 ORM 中显式加载数据](https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html#preventing-implicit-io-when-using-asyncsession)

```python
async def read_board(factory, name):
    async with factory() as session:
        stmt = select(Board).where(Board.name == name).options(selectinload(Board.cards))
        return (await session.scalars(stmt)).one()
```

## 给并发任务分配会话

`AsyncSession` 保存当前事务和工作单元的可变状态。一次请求用 `asyncio.gather` 并发读两个看板时，把工厂传给子任务，由每次 `read_board` 各自创建并关闭会话。两次读取拥有各自的事务边界。如果业务要求多次修改一起提交，把这些操作放进同一会话的单个事务，依次等待。[并发任务中的 AsyncSession](https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html#using-asyncsession-with-concurrent-tasks)

```python
boards = await asyncio.gather(read_board(factory, "API"), read_board(factory, "Ops"))
assert all(inspect(board).detached for board in boards)
assert [[card.title for card in board.cards] for board in boards] == [
    ["health", "login"], ["backup"]
]
```

**自测。** 如果去掉 `read_board` 的 `selectinload`，哪一步能通过，哪一步会失败？先预测，再改动本地示例运行一次。

<details><summary>核对答案</summary>

取出两个 `Board` 和检查 `detached` 都能完成。遍历返回对象的 `board.cards` 时集合仍未加载，详情响应构造失败。`expire_on_commit=False` 只影响提交后的过期策略，无法让一个从未读取的集合自动具备数据。

</details>

[返回复习目录](../README.md) · [下一章 · Alembic 迁移](07-migrations.md)
