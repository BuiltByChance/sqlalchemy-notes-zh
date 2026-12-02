# 03　用 Session 管理一次工单变更

一个工单分配接口要回答三个问题。写入何时发给数据库？失败后哪些修改还有效？返回给调用方的字段能否在会话关闭后读取？本章沿着同一张工单，把每个答案放到可以观察的位置。

在项目根目录运行，示例每次创建新的 SQLite 内存库。阅读各小节时可在同名函数中找到完整断言。[配套代码](../examples/orm_session.py)

```bash
python -m examples.orm_session
```

## 1. 把工单模型映射成表

`DeclarativeBase` 把同一组映射归入一个 `MetaData`。`Mapped[T]` 描述实例属性的 Python 类型，`mapped_column()` 可补充数据库类型及约束。下面模型中的 `owner` 允许为空，`code` 必填且唯一，`id` 用于标识同一行。只有执行 `Base.metadata.create_all(engine)` 才会在这个空库中建表。[官方文档 · 声明式表与类型注解](https://docs.sqlalchemy.org/en/21/orm/declarative_tables.html#orm-annotated-declarative-automated-mapping-with-type-annotations)

```python
class Base(DeclarativeBase):
    pass

class Ticket(Base):
    __tablename__ = "ticket"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    status: Mapped[str] = mapped_column(String(16))
    owner: Mapped[str | None]
```

**观察**　`main` 从数据库反查列定义，验证 `id` 是主键、`owner` 可空、`code` 不可空。`recover_from_duplicate` 对同一个 `code` 做第二次插入，验证唯一约束确实由数据库执行。

## 2. 确定工作单元与事务边界

进程可复用 `Engine` 和 `sessionmaker` 工厂，每个请求或独立任务从工厂取一个 `Session`。会话记录对象的属性变化，flush 时把待处理的变化转换成 SQL。让业务操作的调用方界定事务，内部的修改函数可以共同使用一个会话。下面是 `query_and_update` 中的一次完整写入边界。[官方文档 · 事务上下文](https://docs.sqlalchemy.org/en/21/orm/session_basics.html#framing-out-a-begin-commit-rollback-block) · [工厂的用法](https://docs.sqlalchemy.org/en/21/orm/session_basics.html#using-a-sessionmaker)

```python
sessions = sessionmaker(engine)
with sessions.begin() as session:
    ticket = session.get(Ticket, ticket_id)
    ticket.status = "assigned"
    ticket.owner = "lin"
```

正常退出 `sessions.begin()` 时，两项修改一起提交。异常离开时回滚，随后关闭会话。普通的 `with sessions() as session` 只管理会话生命周期，需要保存修改时可显式调用 `commit()`。示例的 `rollback_update` 使用后者，先查到 `closed`，回滚后又读到 `assigned`。

## 3. 看清新增、主键与对象状态

`create_ticket` 给对象保留一个 Python 引用，依次观察以下状态。`inspect(ticket)` 读取 ORM 状态，不会因为查看状态而加载属性。[官方文档 · 对象状态](https://docs.sqlalchemy.org/en/21/orm/session_state_management.html#quickie-intro-to-object-states) · [按主键取对象](https://docs.sqlalchemy.org/en/21/orm/session_basics.html#get-by-primary-key)

| 时点 | 可以检查的结果 | 数据库与会话发生了什么 |
| --- | --- | --- |
| 构造 `Ticket(...)` 后 | `inspect(ticket).transient` | 目前是一个新 Python 对象 |
| `session.add(ticket)` 后 | `inspect(ticket).pending` | 已登记为待插入 |
| `session.flush()` 后 | `inspect(ticket).persistent`、`ticket.id` 有值 | INSERT 已执行，事务仍可回滚 |
| `session.commit()` 后 | `"status" in inspect(ticket).expired_attributes` | 默认过期策略让属性在下次使用时重新读取 |
| `with sessions()` 结束后 | `inspect(ticket).detached` | 对象脱离会话，此时访问未加载或已过期的属性需要重新关联会话 |

同一会话、同一映射、同一主键对应相同的 Python 实例。本例在对象未过期时调用 `session.get(Ticket, ticket_id)`，会话可直接使用身份映射（identity map）里的对象。按 `code` 查询仍会发 SELECT，返回行映射到同一实例。`query_and_update` 用 `is` 验证这一点。[官方文档 · Session 和查询缓存](https://docs.sqlalchemy.org/en/21/orm/session_basics.html#is-the-session-a-cache)

```python
ticket = session.get(Ticket, ticket_id)
by_code = session.scalars(select(Ticket).where(Ticket.code == "T-1")).one()
assert ticket is by_code
```

默认提交后的第一次 `ticket.status` 访问把 `open` 读回。要手动控制时，`session.expire(ticket, ["status"])` 把字段标记为过期，`session.refresh(ticket, ["status"])` 立即发 SQL 读回该字段。`create_ticket` 分别检查两步的 `expired_attributes`。接口如果需要返回字段值，可以在会话内完成投影或构造返回值，避免序列化阶段才触发数据库读取。[官方文档 · 属性过期与刷新](https://docs.sqlalchemy.org/en/21/orm/session_state_management.html#refreshing-expiring)

## 4. 读取实体或投影，并验证自动 flush

要继续修改工单，用 `session.scalars(select(Ticket))` 得到实体。要组装列表响应，用 `session.execute(select(Ticket.code, Ticket.status, Ticket.owner))` 得到包含三个字段的 `Row`。`scalars()` 默认只取每行第一个元素，多列投影用它会丢掉后面的字段。`one()` 要求恰好一行，适合通过唯一键读取并把缺失当作异常的场合。[官方文档 · 选择 ORM 实体或属性](https://docs.sqlalchemy.org/en/21/orm/queryguide/select.html#selecting-orm-entities-and-attributes)

```python
ticket.status = "assigned"
ticket.owner = "lin"
assert ticket in session.dirty
stmt = select(Ticket.code, Ticket.status, Ticket.owner).where(Ticket.id == ticket_id)
row = session.execute(stmt).one()
assert tuple(row) == ("T-1", "assigned", "lin")
assert ticket not in session.dirty
```

**观察**　查询取的是数据库列值。查询之前发生了 autoflush，所以本事务已经能读到刚赋的两个值，退出 `sessions.begin()` 时才提交。`recover_from_duplicate` 里另有一个对照实验，有一张已保存工单时再 `add(Ticket(code="T-2", ...))`，在 `with session.no_autoflush` 内计数仍为 1，离开该块后再次执行 ORM 计数得到 2。`commit()` 仍会 flush 待处理的变化。[官方文档 · Flush 时机](https://docs.sqlalchemy.org/en/21/orm/session_basics.html#flushing)

**2.0 与 2.1 的差异**　默认配置下，两者执行上面的 ORM SELECT 都会 autoflush。2.1 将这一行为扩展到通过 `Session.execute()` 执行的 Core 语句和文本 SQL。下面的小实验可在项目根目录的 Python 解释器中单独运行，2.1 输出 `1`，2.0 输出 `0`。[官方文档 · 2.1 autoflush 变更](https://docs.sqlalchemy.org/en/21/changelog/migration_21.html#session-autoflush-behavior-simplified-to-be-unconditional)

```python
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from examples.orm_session import Base, Ticket

engine = create_engine("sqlite://")
Base.metadata.create_all(engine)
with Session(engine) as session:
    session.add(Ticket(code="probe", status="open"))
    print(session.execute(text("SELECT count(*) FROM ticket")).scalar_one())
engine.dispose()
```

## 5. 回滚、修复失败的会话与删除

**主动回滚**　`rollback_update` 先更新为 `closed` 并显式 flush，再查状态得到 `closed`。调用 `rollback()` 后，原先已持久化的工单属性过期，再读 `ticket.status` 得到上一次成功提交的 `assigned`。这组值可以区分“当前事务已经执行 SQL”和“修改已经提交”。[官方文档 · 回滚](https://docs.sqlalchemy.org/en/21/orm/session_basics.html#rolling-back)

**约束错误**　`recover_from_duplicate` 手动管理事务，让第二个 `T-1` 在 flush 时触发 `IntegrityError`。此时 `session.is_active` 为假，继续执行计数会得到 `PendingRollbackError`。显式 `session.rollback()` 后，同一个会话可以开启下一笔事务并保存 `T-2`。在 `with sessions.begin()` 写法中也可以把异常处理放在块外，由上下文先完成回滚。[官方文档 · Flush 失败后的会话状态](https://docs.sqlalchemy.org/en/21/orm/session_basics.html#flushing)

```python
try:
    session.add(Ticket(code="T-1", status="duplicate"))
    session.flush()
except IntegrityError:
    session.rollback()
```

**删除**　`delete_ticket` 调用 `session.delete(ticket)` 后，对象先出现在 `session.deleted`。flush 后 `inspect(ticket).deleted` 成立。提交后对象脱离会话，另一个会话通过原主键读取返回 `None`，库里只剩 `T-2`。[官方文档 · 删除对象](https://docs.sqlalchemy.org/en/21/orm/session_basics.html#deleting)

## 复习时遮住右列

| 问题 | 用实验核对答案 |
| --- | --- |
| 创建父记录后，本事务还要用它的数据库生成主键，最早何时可用？ | `create_ticket` 的 `flush()` 后已有 `ticket.id`，仍可回滚。 |
| 为什么还没调用 commit，按列读到的状态已经改变？ | `query_and_update` 先触发 autoflush，SELECT 在同一事务中执行。 |
| 新增碰到唯一约束，只捕获异常就继续查会怎样？ | `recover_from_duplicate` 实际捕获 `PendingRollbackError`，回滚后才恢复。 |
| 返回结果跨越会话边界时，怎样避免稍后才加载工单属性？ | `query_and_update` 直接查询响应需要的三个列，退出会话后仍可读这条 `Row`。 |

[返回复习目录](../README.md) · [下一章 · 关系映射与加载策略](04-relationships.md)
