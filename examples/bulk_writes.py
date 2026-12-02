"""Run with python -m examples.bulk_writes."""

from sqlalchemy import create_engine, func, inspect, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class Reading(Base):
    __tablename__ = "reading"

    id: Mapped[int] = mapped_column(primary_key=True)
    sensor: Mapped[str] = mapped_column("sensor_key", unique=True)
    value: Mapped[int]


def insert_readings(session: Session) -> None:
    rows = [{"sensor": "west", "value": 21}, {"sensor": "east", "value": 13}]
    stmt = insert(Reading).returning(Reading.id, sort_by_parameter_order=True)
    ids = session.scalars(stmt, rows).all()
    assigned = {row["sensor"]: pk for row, pk in zip(rows, ids, strict=True)}
    saved = session.execute(select(Reading.sensor, Reading.id)).all()
    assert dict(saved) == assigned
    assert assigned == {"west": 1, "east": 2}
    print(f"ordered IDs: west={assigned['west']}, east={assigned['east']}")


def update_loaded_readings(session: Session) -> None:
    by_sensor = {reading.sensor: reading for reading in session.scalars(select(Reading))}
    east, west = by_sensor["east"], by_sensor["west"]
    calibration = update(Reading).where(Reading.value < 20).values(value=Reading.value + 5)
    session.execute(calibration.execution_options(synchronize_session="fetch"))
    assert (east.value, west.value) == (18, 21)
    print(f"fetch: east={east.value}, west={west.value}")

    correction = update(Reading).where(Reading.sensor == "east").values(value=25)
    session.execute(correction.execution_options(synchronize_session=False))
    stored = session.scalar(select(Reading.value).where(Reading.sensor == "east"))
    assert east.value == 18 and stored == 25
    print(f"sync off: object={east.value}, database={stored}")
    session.refresh(east)
    assert east.value == 25


def upsert_readings(session: Session) -> None:
    east = session.scalars(select(Reading).where(Reading.sensor == "east")).one()
    original_id = east.id
    incoming = sqlite_insert(Reading).values(
        [{"sensor": "east", "value": 31}, {"sensor": "north", "value": 5}]
    )
    stmt = incoming.on_conflict_do_update(
        index_elements=[Reading.sensor],
        set_={"value": incoming.excluded.value},
    ).returning(Reading)

    for _ in range(2):  # Replay the same two readings.
        result = session.scalars(stmt, execution_options={"populate_existing": True})
        changed = {reading.sensor: reading for reading in result}
        assert changed["east"] is east and east.id == original_id and east.value == 31
        assert changed["north"].value == 5
        assert session.scalar(select(func.count()).select_from(Reading)) == 3
    print("upsert replay: east=31, north=5, rows=3")


def flush_object(session: Session) -> None:
    south = Reading(sensor="south", value=4)
    session.add(south)
    assert inspect(south).pending
    session.flush()
    assert inspect(south).persistent and south.id is not None
    south.value = 8
    assert south in session.dirty
    session.flush()
    assert session.scalar(select(Reading.value).where(Reading.id == south.id)) == 8
    print("unit of work: south=8")


def main() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    try:
        Base.metadata.create_all(engine)
        sessions = sessionmaker(engine)
        for operation in (insert_readings, update_loaded_readings, upsert_readings, flush_object):
            with sessions.begin() as session:
                operation(session)
        with sessions() as session:
            actual = dict(session.execute(select(Reading.sensor, Reading.value)).all())
            assert actual == {"west": 21, "east": 31, "north": 5, "south": 8}
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
