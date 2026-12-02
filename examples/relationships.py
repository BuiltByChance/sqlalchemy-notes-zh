"""Run with python -m examples.relationships."""

from __future__ import annotations

from sqlalchemy import Column, Engine, ForeignKey, Table, create_engine, event, func, select
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    joinedload,
    mapped_column,
    raiseload,
    relationship,
    selectinload,
    sessionmaker,
)


class Base(DeclarativeBase):
    pass


task_tag = Table(
    "task_tag",
    Base.metadata,
    Column("task_id", ForeignKey("task.id"), primary_key=True),
    Column("tag_id", ForeignKey("tag.id"), primary_key=True),
)


class Project(Base):
    __tablename__ = "project"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    tasks: Mapped[list[Task]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="Task.id"
    )


class Task(Base):
    __tablename__ = "task"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(unique=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id"), index=True)
    project: Mapped[Project] = relationship(back_populates="tasks")
    tags: Mapped[list[Tag]] = relationship(secondary=task_tag, back_populates="tasks")


class Tag(Base):
    __tablename__ = "tag"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    tasks: Mapped[list[Task]] = relationship(secondary=task_tag, back_populates="tags")


def seed_projects(sessions: sessionmaker[Session]) -> None:
    urgent = Tag(name="urgent")
    login = Task(title="login", tags=[urgent])
    retry = Task(title="retry", tags=[urgent])
    api = Project(name="api", tasks=[login, Task(title="logout")])
    assert login.project is api
    with sessions.begin() as session:
        session.add_all([api, Project(name="jobs", tasks=[retry]), Project(name="ops")])
        assert login in session and urgent in session
        session.flush()
        assert login.project_id == api.id
        assert session.scalar(select(func.count()).select_from(task_tag)) == 2
    print("seed: 3 projects, 3 tasks, 1 shared tag, 2 tag links")


def compare_loaders(engine: Engine, sessions: sessionmaker[Session]) -> None:
    # Count the physical rows for the same parent/child outer join.
    with sessions() as session:
        rows = session.execute(
            select(Project.name, Task.title).outerjoin(Project.tasks).order_by(Project.name, Task.title)
        ).all()
        assert rows == [("api", "login"), ("api", "logout"), ("jobs", "retry"), ("ops", None)]
    select_statements: list[str] = []

    def record_select(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            select_statements.append(statement)

    event.listen(engine, "before_cursor_execute", record_select)
    try:
        base_query = select(Project).order_by(Project.name)
        queries = (
            ("lazy", base_query, 4),
            ("selectin", base_query.options(selectinload(Project.tasks)), 2),
            ("joined", base_query.options(joinedload(Project.tasks)), 1),
        )
        for strategy, query, expected_count in queries:
            select_statements.clear()
            with sessions() as session:
                result = session.scalars(query)
                if strategy == "joined":
                    result = result.unique()
                counts = [(project.name, len(project.tasks)) for project in result]
            assert counts == [("api", 2), ("jobs", 1), ("ops", 0)]
            assert len(select_statements) == expected_count
            print(f"{strategy}: {len(select_statements)} SELECT, tasks={counts}")
    finally:
        event.remove(engine, "before_cursor_execute", record_select)


def loading_errors(sessions: sessionmaker[Session]) -> None:
    with sessions() as session:
        query = select(Project).options(joinedload(Project.tasks))
        try:
            session.scalars(query).all()
        except InvalidRequestError as exc:
            assert "unique()" in str(exc)
        else:
            raise AssertionError("joined eager loading a collection requires unique()")

    with sessions() as session:
        query = select(Project).where(Project.name == "api").options(raiseload(Project.tasks))
        api = session.scalars(query).one()
        try:
            len(api.tasks)
        except InvalidRequestError:
            pass
        else:
            raise AssertionError("raiseload should reject an unloaded collection access")
    print("loader errors: missing unique() and unexpected lazy load detected")


def remove_links_and_children(sessions: sessionmaker[Session]) -> None:
    with sessions.begin() as session:
        login = session.scalars(select(Task).where(Task.title == "login")).one()
        urgent = login.tags[0]
        login.tags.remove(urgent)
        session.flush()
        assert session.scalar(select(func.count()).select_from(task_tag)) == 1
        assert [task.title for task in urgent.tasks] == ["retry"]

        login.project.tasks.remove(login)
        login_id = login.id
        session.flush()
        assert session.get(Task, login_id) is None

        api = session.scalars(select(Project).where(Project.name == "api")).one()
        session.delete(api)
    with sessions() as session:
        assert session.scalars(select(Task.title)).all() == ["retry"]
        assert session.scalars(select(Tag.name)).all() == ["urgent"]
        assert session.scalar(select(func.count()).select_from(task_tag)) == 1
    print("after unlink, orphan removal and project delete: retry / urgent")


def main() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    try:
        Base.metadata.create_all(engine)
        sessions = sessionmaker(engine)
        seed_projects(sessions)
        compare_loaders(engine, sessions)
        loading_errors(sessions)
        remove_links_and_children(sessions)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
