# 04　映射项目、任务与标签，并量出 N+1

项目列表接口返回每个项目和它的任务。示例里 `api` 有两个任务，`jobs` 有一个，`ops` 暂无任务。先把这三组数据写进库，再用三种方式读取同一份响应，最后删除一个项目，检查共享标签是否仍然存在。

在项目根目录运行，示例会创建独立的 SQLite 内存库，打印实际发往数据库的 SELECT 数量。[配套代码](../examples/relationships.py)

```bash
python -m examples.relationships
```

## 1. 一对多的两端分别写什么

`Task.project_id` 是外键列，每条任务行指向一个项目。`Project.tasks` 是 Python 侧的集合，`Task.project` 是 Python 侧的单个对象。成对的 `back_populates` 让两端的属性变更同步。`Mapped[list[Task]]` 和 `Mapped[Project]` 分别表达两个方向的访问形态。[官方文档 · 一对多](https://docs.sqlalchemy.org/en/21/orm/basic_relationships.html#one-to-many) · [多对一](https://docs.sqlalchemy.org/en/21/orm/basic_relationships.html#many-to-one)

```python
# Project 中
tasks: Mapped[list[Task]] = relationship(
    back_populates="project", cascade="all, delete-orphan", order_by="Task.id"
)

# Task 中
project_id: Mapped[int] = mapped_column(ForeignKey("project.id"), index=True)
project: Mapped[Project] = relationship(back_populates="tasks")
```

**观察**　`seed_projects` 把 `login` 放进 `api.tasks`，立即可见 `login.project is api`。只需把项目加入会话，`save-update` 级联就会将项目中的新任务登记为待插入对象。flush 写入父表、取得主键，再写入子表，此时可以验证 `login.project_id == api.id`。[官方文档 · save-update 级联](https://docs.sqlalchemy.org/en/21/orm/cascades.html#save-update)

## 2. 多对多如何保存与解除关联

`login` 和 `retry` 两个任务共享同一个 `urgent` 标签。中间表 `task_tag` 用两个外键组成主键，让每个“任务、标签”组合最多出现一次。在关系两端配置 `secondary=task_tag` 后，修改 Python 集合就能让 ORM 插入或删除对应的中间表行。[官方文档 · 多对多](https://docs.sqlalchemy.org/en/21/orm/basic_relationships.html#many-to-many) · [删除关联表行](https://docs.sqlalchemy.org/en/21/orm/basic_relationships.html#deleting-rows-from-the-many-to-many-table)

```python
task_tag = Table(
    "task_tag", Base.metadata,
    Column("task_id", ForeignKey("task.id"), primary_key=True),
    Column("tag_id", ForeignKey("tag.id"), primary_key=True),
)
# Task 中
tags: Mapped[list[Tag]] = relationship(secondary=task_tag, back_populates="tasks")
# Tag 中
tasks: Mapped[list[Task]] = relationship(secondary=task_tag, back_populates="tags")
```

**观察**　`seed_projects` 得到 1 个标签、2 条关联。`remove_links_and_children` 执行 `login.tags.remove(urgent)` 并 flush 后，中间表还剩 1 行，`urgent.tasks` 仍包含 `retry`。这次操作的数据库含义是解除某条任务与标签的关联。

## 3. 对同一个响应测三次 SELECT 数量

`compare_loaders` 每轮打开全新的 `Session`，以免上轮已加载的集合影响计数。监听器挂在 `Engine` 的 `before_cursor_execute` 上，只统计三个读取场景内实际执行的 SELECT。父项目按名称排序，遍历每个项目时都取 `len(project.tasks)`。空项目也参与比较。[官方文档 · SQL 游标事件](https://docs.sqlalchemy.org/en/21/core/events.html#sqlalchemy.events.ConnectionEvents.before_cursor_execute)

| 查询方式 | 实际 SELECT 数 | 本轮发生的读取 |
| --- | ---: | --- |
| 默认 lazy | 4 | 一次查出 3 个项目。首次访问每个项目各自的任务集合，再发一次 SELECT，包括空项目。 |
| `selectinload(Project.tasks)` | 2 | 先查项目，再用一条含 `WHERE project_id IN (...)` 的语句读取这三个项目的任务。 |
| `joinedload(Project.tasks)`，结果调用 `unique()` | 1 | 一条 LEFT OUTER JOIN 同时读取父子，把数据库行组装为 3 个项目与各自的任务集合。 |

三个结果都必须是 `[("api", 2), ("jobs", 1), ("ops", 0)]`。实现列表响应时，如果会遍历每个项目尚未加载的任务集合，项目数为 N 时，默认 lazy 在本模型中产生 1+N 次查询。`selectinload` 适合按一批父键读取集合。父键很多时会分批读取子记录。[官方文档 · Lazy loading](https://docs.sqlalchemy.org/en/21/orm/queryguide/relationships.html#lazy-loading) · [Select IN loading](https://docs.sqlalchemy.org/en/21/orm/queryguide/relationships.html#select-in-loading)

```python
stmt = select(Project).order_by(Project.name).options(selectinload(Project.tasks))
projects = session.scalars(stmt).all()
counts = [(project.name, len(project.tasks)) for project in projects]
```

**为什么 joinedload 需要 `unique()`？** `api` 的两个任务会让它在连接结果中出现两次，`ops` 以一行空子记录保留。`compare_loaders` 用显式外连接验证数据库实际产生四行。对集合使用 `joinedload` 时，`unique()` 按实体身份在 ORM 结果中去重。数据库仍传输这四行。父列越宽、子集合越大，重复传输的成本越值得测量。`loading_errors` 另跑一遍省略 `unique()` 的查询，消费结果时会捕获 `InvalidRequestError`。[官方文档 · Joined eager loading](https://docs.sqlalchemy.org/en/21/orm/queryguide/relationships.html#joined-eager-loading)

```python
stmt = select(Project).order_by(Project.name).options(joinedload(Project.tasks))
projects = session.scalars(stmt).unique().all()
```

**让多余的读取直接暴露**　`loading_errors` 用 `raiseload(Project.tasks)` 查询 `api`，再访问 `api.tasks`，会立刻得到 `InvalidRequestError`。在测试列表接口的序列化代码时，这样可以定位到底哪个字段访问试图触发隐式 SQL。[官方文档 · raiseload](https://docs.sqlalchemy.org/en/21/orm/queryguide/relationships.html#preventing-unwanted-lazy-loads-using-raiseload)

## 4. 验证级联删除的作用范围

任务归属于单个项目，标签则可跨任务共享。示例在 `Project.tasks` 上配置 `cascade="all, delete-orphan"`。`delete` 让通过 `Session.delete()` 删除项目时一并删除其任务。`delete-orphan` 还会在从项目集合移除任务时删除该任务。`Task.tags` 保留普通多对多关系配置。[官方文档 · delete](https://docs.sqlalchemy.org/en/21/orm/cascades.html#delete) · [delete-orphan](https://docs.sqlalchemy.org/en/21/orm/cascades.html#delete-orphan)

| `remove_links_and_children` 中的操作 | 可复现的检查 |
| --- | --- |
| `login.tags.remove(urgent)` 并 flush | 中间表从 2 行变成 1 行，`urgent` 仍关联 `retry`。 |
| `login.project.tasks.remove(login)` 并 flush | `session.get(Task, login_id) is None`，孤立的任务已删除。 |
| `session.delete(api)`，提交 | `api` 原有的另一条任务 `logout` 被级联删除。新会话中，任务只剩 `retry`，标签只剩 `urgent`。 |

这里测的是 ORM 工作单元遍历关系时产生的删除。把操作改成按条件执行 `delete(Project)` 会绕过这些对象级规则。需要让其他 SQL 客户端的删除也能级联时，应在数据库外键上配置并验证 `ON DELETE` 行为。[官方文档 · ORM 与外键 ON DELETE](https://docs.sqlalchemy.org/en/21/orm/cascades.html#using-foreign-key-on-delete-cascade-with-orm-relationships)

## 复习时遮住右列

| 问题 | 用实验核对答案 |
| --- | --- |
| `ops` 没有任务，为什么默认加载还要查一次？ | 这个会话里 `ops.tasks` 尚未加载，需要发 SQL 才知道结果为空。 |
| 三个项目改用 joinedload 后，数据库返回几行，Python 得到几个项目？ | 外连接返回 4 行，`unique()` 后得到 3 个项目，`ops` 保留空集合。 |
| 为什么取消 `login` 的紧急标签不会影响 `retry`？ | 两个任务共享同一条标签记录，解除关联只删除 `task_tag` 中匹配的那一行。 |
| 从 `api.tasks` 移除 `login` 与从 `login.tags` 移除 `urgent` 有什么区别？ | 前者触发 `delete-orphan` 删除子记录，后者仅解除两个可独立存在的对象之间的关联。 |

[返回复习目录](../README.md) · [下一章 · 服务事务与并发更新](05-transactions.md)
