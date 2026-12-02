# 07　让表结构随版本演进

工单系统上线时只有主题，下一版要求每条工单都有状态。空库直接建出最终模型只能验证建表。要验证升级路径，先按旧版本建表、写入真实形态的数据，再让 Alembic 执行版本脚本。[Alembic 教程](https://alembic.sqlalchemy.org/en/latest/tutorial.html)

从项目根目录运行下列命令。实验在同一条 SQLite 内存连接上执行所有步骤，每次启动都是新库。[运行入口](../examples/migrations_demo.py) · [Alembic 迁移环境](../examples/migration_lab/env.py)

```shell
python -m examples.migrations_demo
```

```text
v1: id, subject; ticket 1=login
candidate: add ticket.status
v2: id, subject, status; ticket 1=login/queued
downgrade v1: id, subject; ticket 1=login
```

## 识别数据库所在的修订

每个迁移脚本声明 `revision` 和 `down_revision`。第一个脚本是 `v1`，父修订为 `None`；第二个为 `v2`，父修订为 `v1`。`head` 在这条线性历史中指向最新脚本 `v2`。数据库通常用 `alembic_version` 记录自己已经走到哪一步。Alembic 据此沿修订图选择要执行的 `upgrade()` 或 `downgrade()`。[迁移环境与脚本结构](https://alembic.sqlalchemy.org/en/latest/tutorial.html#the-migration-environment) · [查询数据库修订与脚本历史](https://alembic.sqlalchemy.org/en/latest/tutorial.html#getting-information)

在示例里，`cfg.attributes["connection"]` 把同一连接交给 `env.py`。`command.upgrade` 调用的就是 Alembic 的升级命令。检查修订号和实际列名，再插入旧工单，可以区分“版本已被记录”和“表结构符合预期”。[共享迁移连接](https://alembic.sqlalchemy.org/en/latest/cookbook.html#sharing-a-connection-across-one-or-more-programmatic-migration-commands) · [v1 脚本](../examples/migration_lab/versions/v1_create_ticket.py)

```python
context = MigrationContext.configure(conn)
assert context.get_current_revision() is None
command.upgrade(cfg, "v1")
assert context.get_current_revision() == "v1"
assert column_names(conn) == ["id", "subject"]
conn.execute(sa.text("INSERT INTO ticket (id, subject) VALUES (1, 'login')"))
```

## 从模型差异生成候选操作

在标准 Alembic 工程中，`env.py` 通过 `target_metadata=Base.metadata` 提供目标结构，`alembic revision --autogenerate -m "add ticket status"` 将检测到的差异写入候选脚本。它比较当前库和已导入的模型元数据。业务数据如何填充、两列名称变化是否代表重命名，都需要开发者复核。列重命名可能表现成删旧列和增新列，直接采用会丢掉旧值。[Autogenerate 的检测范围](https://alembic.sqlalchemy.org/en/latest/autogenerate.html#what-does-autogenerate-detect-and-what-does-it-not-detect)

本实验直接调用同一套比较 API 并检查结果。`target_schema()` 声明最终的三列。比较后操作树里恰有一个 `AddColumnOp`，列名为 `ticket.status`，检查数据库仍能看到原来的两列。真正执行的版本脚本单独保存在 `versions` 目录。[Autogeneration API](https://alembic.sqlalchemy.org/en/latest/api/autogenerate.html#alembic.autogenerate.produce_migrations)

```python
candidate = produce_migrations(context, target_schema())
(table_changes,) = candidate.upgrade_ops.ops
(addition,) = table_changes.ops
assert isinstance(addition, AddColumnOp)
assert (addition.table_name, addition.column.name) == ("ticket", "status")
assert column_names(conn) == ["id", "subject"]
```

## 让历史记录也满足新约束

升级 v2 时，工单 `1` 已经存在。新增非空列的同时，`server_default="queued"` 给数据库定义了默认值。SQLite 中，读取历史工单能得到 `queued`，此后插入时省略该列也使用这一默认值。Python 端的 `default=` 只在适用的 SQLAlchemy 写入路径参与取值，无法让数据库为此次 ALTER 中的旧行提供值。[Alembic add_column](https://alembic.sqlalchemy.org/en/latest/ops.html#alembic.operations.Operations.add_column) · [v2 脚本](../examples/migration_lab/versions/v2_ticket_status.py)

```python
def upgrade():
    op.add_column(
        "ticket",
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
    )
```

`command.upgrade(cfg, "head")` 后，示例分别核对修订 `v2`、三列的实际名称、`produce_migrations` 返回的空操作集，以及旧行 `("login", "queued")`。最后一项验证历史数据的业务含义，单看列名无法得出该结论。[Alembic 升级流程](https://alembic.sqlalchemy.org/en/latest/tutorial.html#running-our-first-migration)

## 验证降级时会失去什么

脚本先把旧工单改为 `closed`，再执行 `command.downgrade(cfg, "v1")`。v2 的 `downgrade()` 通过 `batch_alter_table` 删除 `status` 列。Alembic 在 SQLite 上可按需要重建表和复制保留的列。结果是修订回到 `v1`，`id=1` 的 `subject` 仍为 `login`，记录过的状态值随列删除。[Alembic 批处理迁移](https://alembic.sqlalchemy.org/en/latest/batch.html) · [降级命令](https://alembic.sqlalchemy.org/en/latest/tutorial.html#downgrading)

```python
def downgrade():
    with op.batch_alter_table("ticket") as batch:
        batch.drop_column("status")
```

**自测。** 降回 v1 后再次升级到 v2，旧工单的状态会是 `closed` 还是 `queued`？要验证预测，在示例的降级检查后、连接退出前添加以下两行并再运行。

```python
command.upgrade(cfg, "head")
assert conn.scalar(sa.text("SELECT status FROM ticket WHERE id = 1")) == "queued"
```

第二次加列会再次使用数据库默认值。需要保留人工更新的状态时，应在删除列前安排数据备份或单独的数据迁移。

[返回复习目录](../README.md) · [下一章 · 批量写入与方言](08-bulk-and-dialects.md)
