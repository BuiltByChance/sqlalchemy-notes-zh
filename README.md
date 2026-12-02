# SQLAlchemy 后端开发复习笔记

同一笔写入，什么时候只是 Python 对象变了，什么时候数据库已经执行 SQL，什么时候另一个请求才能读到提交的结果？这套笔记从这个区别出发，沿着 **连接 → 语句 → 对象 → 事务** 展开，再进入异步访问、数据库迁移和批量同步。每章都能单独运行，有固定输入、预期结果和断言。

示例固定使用 **SQLAlchemy 2.1.9**，按 SQLAlchemy 2.1 官方文档编写。迁移实验使用 **Alembic 1.20.1**。各章就近链接对应的 API 或教程小节。版本核对日期为 2026-12-02。[SQLAlchemy 发布页](https://www.sqlalchemy.org/download.html) · [SQLAlchemy Unified Tutorial](https://docs.sqlalchemy.org/en/21/tutorial/index.html) · [Alembic 教程](https://alembic.sqlalchemy.org/en/latest/tutorial.html)

## 跑通第一轮

在项目根目录操作。使用 Python 3.12 或更高版本，以及 Python 自带的 SQLite 3.35 或更高版本。第 5 章使用 Python 3.12 引入的 sqlite3 事务控制参数，部分写入实验需要 SQLite 的 `RETURNING`。本套示例实测环境为 Windows、Python 3.13.14、SQLite 3.50.4。实验使用内存库或自动清理的临时文件。[SQLite 事务控制](https://docs.sqlalchemy.org/en/21/dialects/sqlite.html#transactions-with-sqlite-and-the-sqlite3-driver) · [SQLite RETURNING](https://www.sqlite.org/lang_returning.html)

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m examples
```

**macOS / Linux**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m examples
```

看到 `8/8 chapters passed` 表示所有章节的断言都已通过。如需只跑一章，把最后一条命令里的 `examples` 换成下表中的模块名。章节中简写的 `python` 均指这个虚拟环境的解释器。每次运行都重新准备数据，适合修改一处代码后反复比较。[固定依赖](requirements.txt) · [全部示例入口](examples/__main__.py)

## 复习目录

| 章 | 读完能解释的问题 | 可运行模块 |
| --- | --- | --- |
| [01　连接、表结构与 Core CRUD](docs/01-engine-schema.md) | 谁持有连接？为什么在 `connect()` 中执行过的 DELETE 还会回滚？如何验证约束，怎样选取行或标量？ | `examples.core_basics` |
| [02　查询、统计与分页](docs/02-core-queries.md) | 如何让没有待办工单的团队也出现在报表中？翻页时插入新数据，哪些行会重复？ | `examples.core_queries` |
| [03　ORM 映射与 Session](docs/03-orm-session.md) | flush 后主键为何已经可用？为什么唯一约束报错后，需要先处理事务才能继续查询？ | `examples.orm_session` |
| [04　关系、级联与 N+1](docs/04-relationships.md) | 解除关联会删掉哪些行？列表接口换一种加载策略，结果和 SELECT 次数分别怎样变化？ | `examples.relationships` |
| [05　服务事务、并发更新与连接池](docs/05-transactions.md) | 怎样让扣库存和写预留单一起提交？如何跳过一条坏记录、拒绝旧版本写入、隔离测试数据？ | `examples.transactions` |
| [06　异步数据库访问](docs/06-async.md) | 哪些调用需要 await？两个并发任务怎样分配会话？关闭会话后还能读哪些字段？ | `examples.async_io` |
| [07　Alembic 迁移](docs/07-migrations.md) | 新增非空列时，旧工单会得到什么值？升级、降级后怎样验证数据和修订号？ | `examples.migrations_demo` |
| [08　批量写入与方言](docs/08-bulk-and-dialects.md) | 批量 INSERT 的主键怎样和输入配对？集合更新后内存对象如何同步？已有业务键时如何 upsert？ | `examples.bulk_writes` |

第一轮按 01–05 顺序读，先在每段代码执行前预测结果，再对照示例断言。第二轮可以从手头的接口直接进入相应章节。排列表接口的慢查询看 02、04，排事务内的数据异常看 03、05、08，准备异步改造或表结构上线看 06、07。

## 用三个实验检验是否记牢

| 改动前先作答 | 到哪里验证 |
| --- | --- |
| 父列表共 3 行，其中一个父对象没有子项。惰性加载还会为这个空集合查询吗？ | 运行 04，观察 `ops` 的任务数及三种策略的 SELECT 次数。 |
| 业务代码已经 commit，集成测试还能撤销新增的预留记录吗？谁必须持有最外层事务？ | 运行 05，看请求 D 在会话提交后和测试回滚后的两次读数。 |
| v2 中将工单状态改为 `closed`，降回只有主题列的 v1，再升到 v2，会读到什么？ | 运行 07，按章末自测再次升级，检查旧行的 `status`。 |

服务端迁移到其他数据库时，可以沿用这些示例的业务断言，用目标方言和驱动再跑一遍。第 5 章刻意把两个编辑者安排成先后提交，验证的是跨请求的旧版本检测；实际并发下的锁等待与隔离级别由目标数据库决定。[SQLAlchemy 方言目录](https://docs.sqlalchemy.org/en/21/dialects/index.html) · [版本计数与事务隔离](https://docs.sqlalchemy.org/en/21/orm/versioning.html)
