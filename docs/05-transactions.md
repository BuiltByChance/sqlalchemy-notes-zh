# 05　用库存预留理解事务边界

茶叶库存为 5 件。请求 A 预留 2 件，服务需要同时写入库存和预留记录。如果库存已经扣减，保存预留记录时却发现请求编号重复，调用方应该看到多少库存？用这个问题串起事务、局部回滚和测试隔离，再用文章编辑演示旧版本写入。

从项目根目录运行。脚本在临时目录创建 SQLite 文件，用一行库存、一个请求主键和一篇草稿构造可重复的结果。[完整示例](../examples/transactions.py)

```console
python -m examples.transactions
```

## 1. 两次写入，一次提交

`reserve(session, key, quantity)` 接收已有会话。调用方用 `with sessions.begin() as session` 圈定一次请求的事务。先让数据库在一条 UPDATE 中检查余量并扣减，再插入预留记录。这样，当余量正好等于请求量时，返回值 `0` 表示成功；没有行满足条件才返回 `None`。`flush()` 让主键冲突在当前调用处暴露。[事务上下文](https://docs.sqlalchemy.org/en/21/orm/session_transaction.html#managing-transactions) · [UPDATE 与 RETURNING](https://docs.sqlalchemy.org/en/21/tutorial/data_update.html#using-returning-with-update-delete)

```python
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
```

| `atomic_requests` 的输入 | 在新会话里复查的结果 | 原因 |
| --- | --- | --- |
| 请求 A，2 件 | 余量 3，记录 A | 两次写入一起提交 |
| 重复请求 A，1 件 | 余量仍为 3，记录仍只有 A | INSERT 违反主键约束。异常退出事务块，撤销此前的扣减 |
| 请求 X，4 件 | 余量仍为 3，没有 X | UPDATE 没有匹配行，业务异常触发回滚 |

示例把数量校验放在写库前，并对 `remaining` 设置数据库 `CHECK` 约束。重复编号在这里触发冲突。若接口承诺同一请求重试时返回先前的成功结果，还需定义请求内容的比对与响应行为。

## 2. 批量导入时，只撤销有问题的那条

现在余量为 3，按顺序导入 B、A、C，各预留 1 件。外层用一个事务，每条输入再用 `begin_nested()` 打开保存点。重复的 A 在自己的保存点内先扣减又回滚。B、C 的修改由外层事务一起提交。异常处理放在内层 `with` 外面，使上下文先完成局部回滚。[Using SAVEPOINT](https://docs.sqlalchemy.org/en/21/orm/session_transaction.html#using-savepoint)

```python
with sessions.begin() as session:
    for key in ("B", "A", "C"):
        try:
            with session.begin_nested():
                reserve(session, key, 1)
        except IntegrityError as exc:
            if exc.orig.sqlite_errorname != "SQLITE_CONSTRAINT_PRIMARYKEY":
                raise
            skipped.append(key)
```

**观察**　`import_with_savepoints` 验证跳过名单为 `["A"]`，库中请求为 A、B、C，余量为 1。此处识别的是本实验预留表在 SQLite 驱动上的主键错误。进入 `begin_nested()` 会先 flush 当时已经挂起的对象，即使关闭了 autoflush。需要保护的写入应放在保存点里面。在 SQLAlchemy 2.x 中直接调用 `Session.rollback()` 会回滚最外层事务。[嵌套事务的提交范围](https://docs.sqlalchemy.org/en/21/orm/session_transaction.html#nested-transaction)

## 3. 测试怎样包住业务代码里的 commit

测试持有连接和外层事务，把该连接交给 `Session`，并设置 `join_transaction_mode="create_savepoint"`。业务代码仍可调用 `session.commit()`，它释放会话自己的保存点。测试用例结束时，连接的外层事务统一回滚。参与该测试的操作需要使用注入的会话或连接。[将会话加入外部事务](https://docs.sqlalchemy.org/en/21/orm/session_transaction.html#joining-a-session-into-an-external-transaction-such-as-for-test-suites)

```python
with engine.connect() as conn:
    outer = conn.begin()
    try:
        with Session(bind=conn, join_transaction_mode="create_savepoint") as session:
            reserve(session, "D", 1)
            session.commit()
            assert session.get(Reservation, "D").quantity == 1
    finally:
        outer.rollback()
```

**观察**　会话提交后可以读到 D，外层回滚后在新会话中只剩 A、B、C，余量回到 1。为了让 SQLite 的保存点确实属于外层事务，本章在 Python 3.12+ 上设置 `connect_args={"autocommit": False}`，使用 sqlite3 的现代事务模式。[SQLite 驱动的事务控制](https://docs.sqlalchemy.org/en/21/dialects/sqlite.html#enabling-non-legacy-sqlite-transactional-modes-with-the-sqlite3-or-aiosqlite-driver)

## 4. 两个编辑者，后提交的人能否覆盖已发布的稿件

`Draft` 的 `version` 是非空整数列，映射参数为 `__mapper_args__ = {"version_id_col": version}`。ORM 在 flush 单个对象时，发出的 UPDATE 同时匹配主键和读到的旧版本。匹配成功则推进版本；预期修改一行却匹配零行时，会抛出 `StaleDataError`。[版本计数器](https://docs.sqlalchemy.org/en/21/orm/versioning.html#simple-version-counting)

| `stale_edit` 的顺序 | 观察 |
| --- | --- |
| 编辑者读草稿，结束读事务，并用 `expire_on_commit=False` 保留对象 | 内存中 `version == 1` |
| 发布者在自己的事务中更新标题并提交 | 数据库里变成 `published`、版本 2 |
| 编辑者用旧对象保存 `old edit` | UPDATE 匹配不到版本 1，提交失败并回滚；最后读回 `("published", 2)` |

这样安排能稳定复现跨请求使用旧数据的情况。失败的旧稿可交给调用方决定是否重读、合并。版本检查发生在 ORM 逐对象 flush 路径；第 8 章的按条件批量 UPDATE 需要自己表达业务要求的版本条件。[版本检查适用范围](https://docs.sqlalchemy.org/en/21/orm/versioning.html#configuring-a-version-counter)

## 5. 分清池耗尽与 SQL 执行慢

`pool_capacity` 明确选择 `QueuePool`。`pool_size=1` 表示最多保留一条常驻连接，`max_overflow=0` 禁止溢出连接，`pool_timeout=0.05` 指定借连接时的等待秒数。这些数值为复现实验而设。第一个 `engine.connect()` 的上下文仍持有连接时，第二次借用会超时。离开第一个上下文后，下一次借用可以立即执行 `SELECT 1`。[连接池配置](https://docs.sqlalchemy.org/en/21/core/pooling.html#connection-pool-configuration)

```python
with engine.connect():
    try:
        with engine.connect():
            raise AssertionError("池已满")
    except PoolTimeout:  # sqlalchemy.exc.TimeoutError
        pass
with engine.connect() as conn:
    assert conn.scalar(select(1)) == 1
```

## 复习时先预测，再对照

1. 如果在 `reserve` 中途提交库存扣减，重复 A 会留下什么？会出现余量被再次扣减、预留表却只有一条 A 的不一致。可用第一个实验的快照断言定位。
2. 外层事务最后回滚时，先前已成功释放保存点的 B、C 能留下吗？它们同属外层事务，都会回滚。第三个实验里的 D 演示了这一点。
3. 去掉 `version_id_col` 后还能靠 ORM 捕获这次陈旧写入吗？这次更新将按主键匹配，旧标题可能覆盖新标题，`stale_edit` 的异常断言会失败。
4. 池容量为 1 时，等待借连接的代码是否已经在执行 SQL？它仍在等待连接。第一个借用者归还连接后，后续查询才能发出。

[返回复习目录](../README.md) · [下一章 · 异步接口](06-async.md)
