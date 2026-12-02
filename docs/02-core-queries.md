# 02 · 工单查询：筛选、聚合与翻页

设想你要写两个接口：团队看板返回每个团队的未结工单数，工单列表按优先级分页。前者需要保留计数为零的团队，后者要处理多张工单优先级相同的情况。可先手算下表，再运行代码核对。[完整代码](../examples/core_queries.py)

| 团队 | 工单 ID / 优先级 / 状态 |
| --- | --- |
| api | 101 / 3 / open，102 / 2 / open，103 / 2 / closed |
| data | 104 / 3 / open，105 / 1 / closed |
| ops | 无工单 |
| web | 106 / 3 / closed |

```sh
python -m examples.core_queries
```

```text
core_queries OK | open counts = [2, 1, 0, 0] | next IDs = [106, 102]
```

## 列表接口需要哪些列，由谁提供？

`select()` 接收要返回的列，`where()` 接收行必须满足的条件。这里 `ticket.team_id` 声明了指向 `team.id` 的外键，`join_from(ticket, team)` 可以据此推导连接条件。若存在多条可用外键，则需指明本次查询的 `ON` 条件。[官方 SELECT 与 JOIN 教程](https://docs.sqlalchemy.org/en/21/tutorial/data_select.html#explicit-from-clauses-and-joins)

```python
active = ticket.c.state == "open"
stmt = (
    select(ticket.c.id, team.c.name)
    .join_from(ticket, team)
    .where(active, ticket.c.priority.in_([2, 3]))
    .order_by(ticket.c.id)
)
assert conn.execute(stmt).all() == [(101, "api"), (102, "api"), (104, "data")]
```

传给 `where()` 的多个表达式通过 SQL 的 `AND` 连接。需要表达“任一条件成立”时使用 `or_()`，分页小节有完整示例。`order_by` 确定输出顺序，便于核对数组结果。[官方 WHERE 教程](https://docs.sqlalchemy.org/en/21/tutorial/data_select.html#the-where-clause)

**如果工单引用了不存在的团队，谁来拒绝写入？** SQLite 的外键检查需要对每条物理连接启用。示例在建表前注册 `connect` 事件，新建连接时临时开启驱动的自动提交，执行 `PRAGMA foreign_keys=ON` 后恢复原设置。运行本章会用独立事务插入下列工单，SQLite 返回外键错误，事务回滚；再次查询 ID 900 得到零行。[SQLite 方言的外键配置](https://docs.sqlalchemy.org/en/21/dialects/sqlite.html#foreign-key-support)

```python
try:
    with engine.begin() as conn:
        conn.execute(insert(ticket).values(id=900, team_id=999, priority=1, state="open"))
except IntegrityError as error:
    assert error.orig.sqlite_errorname == "SQLITE_CONSTRAINT_FOREIGNKEY"
else:
    raise AssertionError("预期不存在的团队触发外键错误")
```

## 如何让零工单的团队也出现在报表中？

从完整的团队表出发，对工单做 `LEFT OUTER JOIN`。把“未结”条件放入 `ON`，没有匹配项时团队仍会得到一行，工单列为 `NULL`。然后对右表的主键调用 `count(ticket.id)`，聚合函数会跳过 `NULL`。若用 `count(*)`，补出的那一行也会被计数。[官方 OUTER JOIN](https://docs.sqlalchemy.org/en/21/tutorial/data_select.html#outer-and-full-join) · [GROUP BY 与 HAVING](https://docs.sqlalchemy.org/en/21/tutorial/data_select.html#aggregate-functions-with-group-by-having)

```python
open_count = func.count(ticket.c.id)
counts = (
    select(team.c.name, open_count.label("n"))
    .select_from(team.outerjoin(ticket, and_(team.c.id == ticket.c.team_id, active)))
    .group_by(team.c.id, team.c.name)
    .order_by(team.c.id)
)
```

| 需要的结果 | 在同一实验中执行 | 结果 |
| --- | --- | --- |
| 每个团队的未结数 | `conn.execute(counts).all()` | `[("api", 2), ("data", 1), ("ops", 0), ("web", 0)]` |
| 至少有两张未结工单的团队 | `conn.execute(counts.having(open_count >= 2)).one()` | `("api", 2)` |
| 观察在 WHERE 再筛选右表状态的后果 | `conn.execute(counts.where(active)).all()` | 只剩 `[("api", 2), ("data", 1)]` |

后两行从同一个 `counts` 派生出新语句。`WHERE` 在聚合之前过滤输入行，所以第三行会丢失补出的空行；`HAVING` 在聚合后过滤组，所以第二行可以使用未结总数。[官方 SELECT 构造方式](https://docs.sqlalchemy.org/en/21/tutorial/data_select.html#the-select-sql-expression-construct)

## 何时需要子查询，何时只问是否存在？

**需要聚合值参与外层运算。** 找总工单量最多的团队时，先按 `team_id` 计数，把结果变成带名字的子查询。外层可以把 `totals.c.n` 当作一列来连接、排序或投影。示例按 `team.id` 打破并列，返回 `("api", 3)`。[官方 FROM 子查询教程](https://docs.sqlalchemy.org/en/21/tutorial/data_select.html#subqueries-and-ctes)

```python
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
```

**只关心是否有匹配行。** 找出没有未结工单的团队，可以构造相关 `NOT EXISTS`。子查询中的 `ticket.c.team_id == team.c.id` 关联的是外层当前团队；缺少这个条件，所有团队都会回答同一个全库问题。结果同时包含从未收到工单的 ops 和只有已结工单的 web。[官方 EXISTS 教程](https://docs.sqlalchemy.org/en/21/tutorial/data_select.html#exists-subqueries)

```python
has_open = select(ticket.c.id).where(ticket.c.team_id == team.c.id, active).exists()
no_open = select(team.c.name).where(~has_open).order_by(team.c.id)
assert conn.execute(no_open).scalars().all() == ["ops", "web"]
```

## 下一页从哪里继续？

按优先级降序排列时，101、104、106 的优先级都是 3。再用唯一的 ID 升序打破并列，页面就有了确定的边界。每页两行时，首页为 101、104，末行游标是 `(priority=3, id=104)`。接下来要取“优先级更低，或同优先级且 ID 更大”的行。这个条件由本例的排序方向推导。[官方 ORDER BY](https://docs.sqlalchemy.org/en/21/tutorial/data_select.html#order-by) · [LIMIT 与 OFFSET API](https://docs.sqlalchemy.org/en/21/core/selectable.html#sqlalchemy.sql.expression.GenerativeSelect.limit)

```python
base = select(ticket.c.id, ticket.c.priority).order_by(ticket.c.priority.desc(), ticket.c.id)
last = conn.execute(base.limit(2)).all()[-1]
after_last = or_(
    ticket.c.priority < last.priority,
    and_(ticket.c.priority == last.priority, ticket.c.id > last.id),
)
assert conn.execute(base.where(after_last).limit(2)).scalars().all() == [106, 102]
```

`pages()` 在两次读之间插入 ID 为 107、优先级为 4 的工单。对同一份新数据执行两种查询，可以直接观察它们的语义。

| 查询第二页的方式 | 插入前 | 插入后 |
| --- | --- | --- |
| `base.offset(2).limit(2)` 跳过当前前两行 | `[106, 102]` | `[104, 106]`，104 再次出现 |
| `base.where(after_last).limit(2)` 从游标之后取行 | `[106, 102]` | `[106, 102]` |

这个实验在单个事务内模拟两次读取之间的数据变化。游标保存的是排序边界；如果已有工单的优先级也会更新，该行仍可能跨过边界。接口若要求两次请求看到完全相同的数据集，还需要约定快照或数据版本。

## 合上笔记自测

1. 将未结统计中的 `count(ticket.id)` 换成 `count(*)`，ops 的数值会怎样变？
2. 查询“从未收到工单的团队”时，怎样改 `has_open`？预期结果是什么？
3. 如果游标只含优先级，使用 `priority < 3` 查询下一页，会漏掉哪一张工单？

**核对**　1. 从 0 变为 1，外连接补出的行会被计入。2. 从子查询移除 `active` 条件，保留团队关联，再取反；结果只剩 `ops`。3. 漏掉 106，它与游标同优先级，ID 排在 104 之后。

[返回复习目录](../README.md) · [下一章 · ORM 映射与 Session](03-orm-session.md)
