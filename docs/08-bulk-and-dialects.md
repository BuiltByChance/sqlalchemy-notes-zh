# 08　用批量 DML 同步传感器读数（选读）

同步任务收到一批 `(设备编号, 读数)`。每台设备只保存一个当前读数。首次导入要把数据库分配的主键回填给调用方，之后要能批量校准、覆盖旧值，并在任务重放时保持每台设备只有一行。

在项目根目录运行。每次启动都会新建 SQLite 内存库，本章使用的 `RETURNING` 需要 SQLite 3.35 或更高版本。[配套代码](../examples/bulk_writes.py) · [SQLite 的 RETURNING 支持](https://docs.sqlalchemy.org/en/21/dialects/sqlite.html#insert-update-delete-returning)

```bash
python -m examples.bulk_writes
```

```text
ordered IDs: west=1, east=2
fetch: east=18, west=21
sync off: object=18, database=25
upsert replay: east=31, north=5, rows=3
unit of work: south=8
```

## 1. 批量新增并将主键配回输入

`Reading.sensor` 在数据库里的列名是 `sensor_key`，并带有唯一约束。将 `insert(Reading)` 和一组参数字典交给 `Session` 时，ORM 按映射属性名读取字典，因此输入写 `{"sensor": "west", ...}`。这种形式允许直接使用导入数据，不必为每行构造持久化对象。[官方文档 · ORM bulk INSERT](https://docs.sqlalchemy.org/en/21/orm/queryguide/dml.html#orm-bulk-insert-statements)

```python
rows = [{"sensor": "west", "value": 21}, {"sensor": "east", "value": 13}]
stmt = insert(Reading).returning(Reading.id, sort_by_parameter_order=True)
ids = session.scalars(stmt, rows).all()
assigned = {row["sensor"]: pk for row, pk in zip(rows, ids, strict=True)}
```

`insert_readings` 故意按 `west, east` 输入。`sort_by_parameter_order=True` 要求 SQLAlchemy 让返回结果对应输入顺序，随后 `zip` 才有可靠的位置含义。示例用数据库中的 `(sensor, id)` 再核对整张映射，得到 `west=1, east=2`。单用 `RETURNING id` 不保证结果顺序，单用 `zip(strict=True)` 只能检查长度。要求顺序可能使 SQLite 逐行发出 INSERT，也可以返回唯一业务键和主键，按业务键建立映射。[官方文档 · RETURNING 与输入顺序](https://docs.sqlalchemy.org/en/21/orm/queryguide/dml.html#correlating-returning-records-with-input-data-order)

## 2. 按条件更新，并观察会话里的旧对象

校准规则是为读数小于 20 的设备统一加 5。`update_loaded_readings` 先把 `east` 和 `west` 都加载进同一个会话，再将筛选和计算交给数据库。`synchronize_session="fetch"` 让 ORM 获得命中行的主键，并同步会话里受影响的对象。具体方言可用 RETURNING 或额外的 SELECT 找到这些主键。[官方文档 · 带 WHERE 的 ORM 更新](https://docs.sqlalchemy.org/en/21/orm/queryguide/dml.html#orm-update-and-delete-with-custom-where-criteria) · [会话同步策略](https://docs.sqlalchemy.org/en/21/orm/queryguide/dml.html#selecting-a-synchronization-strategy)

```python
calibration = update(Reading).where(Reading.value < 20).values(value=Reading.value + 5)
session.execute(calibration.execution_options(synchronize_session="fetch"))
assert (east.value, west.value) == (18, 21)
```

**对照实验**　随后执行第二次 UPDATE，将 `east` 设为 25，显式关闭同步。事务提交前读取 `east.value` 仍是 18，而用 `select(Reading.value)` 向数据库查同一字段已是 25。执行 `session.refresh(east)` 后，原先持有的那个对象也变为 25。读列投影使这个差异可见，再按主键 `get` 同一个未过期实体会命中身份映射。

```python
correction = update(Reading).where(Reading.sensor == "east").values(value=25)
session.execute(correction.execution_options(synchronize_session=False))
stored = session.scalar(select(Reading.value).where(Reading.sensor == "east"))
assert (east.value, stored) == (18, 25)
session.refresh(east)
assert east.value == 25
```

## 3. 用 SQLite 的冲突目标原子地新增或覆盖

在设备编号上建唯一约束，令 SQLite 在一条 INSERT 中决定是插入还是更新，应用无需先查询该设备是否存在。`index_elements=[Reading.sensor]` 对应数据库的 `ON CONFLICT (sensor_key)`，`incoming.excluded.value` 代表本次尝试插入的读数。其他数据库的 upsert API 和冲突语义须查相应方言。[官方文档 · SQLite upsert 及冲突目标](https://docs.sqlalchemy.org/en/21/dialects/sqlite.html#insert-on-conflict-upsert)

```python
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

incoming = sqlite_insert(Reading).values(
    [{"sensor": "east", "value": 31}, {"sensor": "north", "value": 5}]
)
stmt = incoming.on_conflict_do_update(
    index_elements=[Reading.sensor],
    set_={"value": incoming.excluded.value},
).returning(Reading)
result = session.scalars(stmt, execution_options={"populate_existing": True})
changed = {reading.sensor: reading for reading in result}
```

**观察**　已有的 `east` 保留原主键，读数从 25 变为 31。首次出现的 `north` 被插入，读数为 5。`populate_existing=True` 将返回值写回会话里已有的 `east` 实例，脚本用 `is` 和字段值共同验证。随后重放同一条语句，读数保持 31 和 5，设备总数仍为 3。这一结果依赖示例使用覆盖赋值。如果更新表达式改为累加，重放就会再次累加。[官方文档 · upsert 返回 ORM 对象](https://docs.sqlalchemy.org/en/21/orm/queryguide/dml.html#using-returning-with-upsert-statements)

## 4. 何时使用对象工作单元

录入单台设备时，如果后续逻辑要读取新对象主键、继续编辑实例或保存关联对象，可以用 `add` 将对象放进工作单元，再由 `flush` 统一发出积累的变化。`flush_object` 先检查 `south` 为 pending，首次 flush 后读取主键，再将 `value` 从 4 改为 8。此时它出现在 `session.dirty`，第二次 flush 后数据库列值确为 8。一次 flush 可以处理多个对象，只有需要中间结果时才要主动安排这个边界。[官方文档 · 工作单元](https://docs.sqlalchemy.org/en/21/orm/session_basics.html#what-does-the-session-do) · [关系级联实验](04-relationships.md)

| 同步任务的需求 | 本例中的操作 | 如何验证 |
| --- | --- | --- |
| 一批独立字典首次入库，取回 ID | `insert_readings` 用 bulk INSERT | 按设备编号比对数据库存储的 ID 与输入配对结果 |
| 对满足条件的多行统一计算 | `update_loaded_readings` 用带 WHERE 的 UPDATE | 同时检查命中的 `east` 和未命中的 `west` |
| 按业务唯一键重复投递 | `upsert_readings` 用 SQLite upsert | 重放相同数据，核对已有主键、读数和总行数 |
| 让 ORM 跟踪对象状态及变更 | `flush_object` 用 `add + flush` | 检查 pending、persistent、dirty 和数据库列值 |

## 复习时遮住右列

| 问题 | 答案 |
| --- | --- |
| 两个返回 ID 的数量正确，为什么仍可能回填写错设备？ | 行数相同无法说明顺序相同。用 `sort_by_parameter_order` 建立顺序保证，或返回业务键做匹配。 |
| 批量更新后，数据库列为 25，内存对象为 18，应该检查什么？ | 检查 `synchronize_session`。本例关闭了同步，可用 `refresh` 读取当前事务里的值。 |
| 用哪个键判断 `east` 应覆盖现有行，哪个对象代表本次传入的值？ | 唯一设备编号 `sensor_key` 是冲突目标，`incoming.excluded.value` 是这次输入值。 |

[返回复习目录](../README.md)
