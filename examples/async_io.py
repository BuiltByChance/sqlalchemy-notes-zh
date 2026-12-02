"""Run with python -m examples.async_io."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import ForeignKey, URL, inspect, select
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, selectinload


class Base(DeclarativeBase):
    pass


class Board(Base):
    __tablename__ = "board"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    cards: Mapped[list["Card"]] = relationship(lazy="raise", order_by="Card.id")


class Card(Base):
    __tablename__ = "card"

    id: Mapped[int] = mapped_column(primary_key=True)
    board_id: Mapped[int] = mapped_column(ForeignKey("board.id"))
    title: Mapped[str]


async def read_board(factory: async_sessionmaker[AsyncSession], name: str) -> Board:
    async with factory() as session:
        stmt = select(Board).where(Board.name == name).options(selectinload(Board.cards))
        return (await session.scalars(stmt)).one()


async def exercise(database: Path) -> None:
    url = URL.create("sqlite+aiosqlite", database=str(database))
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with factory.begin() as session:
            api = Board(name="API", cards=[Card(title="health"), Card(title="login")])
            session.add_all([api, Board(name="Ops", cards=[Card(title="backup")])])
        assert inspect(api).detached and api.name == "API"
        print(f"commit: {api.name}")

        async with factory() as session:
            board = (await session.scalars(select(Board).where(Board.name == "API"))).one()
            assert "cards" in inspect(board).unloaded
            try:
                _ = board.cards
            except InvalidRequestError as exc:
                assert "lazy='raise'" in str(exc)
                print(f"unloaded cards: {type(exc).__name__}")
            else:
                raise AssertionError("An unloaded collection should raise")

        boards = await asyncio.gather(read_board(factory, "API"), read_board(factory, "Ops"))
        assert all(inspect(board).detached for board in boards)
        titles = [[card.title for card in board.cards] for board in boards]
        assert titles == [["health", "login"], ["backup"]]
        groups = [f"{board.name}=[{', '.join(names)}]" for board, names in zip(boards, titles)]
        print("loaded cards: " + ", ".join(groups))
    finally:
        await engine.dispose()


def main() -> None:
    with TemporaryDirectory() as directory:
        asyncio.run(exercise(Path(directory) / "boards.sqlite"))


if __name__ == "__main__":
    main()
