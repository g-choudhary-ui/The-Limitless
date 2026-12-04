from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
import pytest 
from app.db.base import Base
from app.db.session import SessionLocal, check_db_connection, engine, get_db


def test_base_metadata_naming_conventions() -> None:
    """Base.metadata includes explicit PostgreSQL naming conventions for Alembic."""
    conventions = Base.metadata.naming_convention
    for key in ("ix", "uq", "ck", "fk", "pk"):
        assert key in conventions


def test_engine_and_check_db_connection() -> None:
    """Engine connects to live PostgreSQL and check_db_connection returns True."""
    assert engine.url.drivername.startswith("postgresql")
    assert check_db_connection() is True


def test_get_db_session_lifecycle() -> None:
    """get_db yields an active Session, runs a query, and closes cleanly."""
    gen = get_db()
    db = next(gen)
    assert isinstance(db, Session)
    assert db.execute(text("SELECT 1")).scalar() == 1
    gen.close()


def test_session_rollback_on_error() -> None:
    """An invalid SQL statement rolls back cleanly and leaves the session usable."""
    db = SessionLocal()
    try:
        try:
            db.execute(text("SELECT * FROM non_existent_table_xyz"))
            assert False, "Expected SQLAlchemyError for missing table"
        except SQLAlchemyError:
            db.rollback()

        assert db.execute(text("SELECT 1")).scalar() == 1
    finally:
        db.close()



def test_check_db_connection_returns_false_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """check_db_connection returns False instead of crashing if Postgres is down."""

    def broken_connect():
        raise SQLAlchemyError("Simulated database outage")

    monkeypatch.setattr(engine, "connect", broken_connect)

    assert check_db_connection() is False