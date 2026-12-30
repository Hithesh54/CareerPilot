"""Tests use their own database, so they never touch real records."""

from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.models import Base
from app.services import claude
from app.settings import settings

TEST_DB = "careerpilot_test"
BACKEND = Path(__file__).resolve().parents[1] / "backend"


@pytest.fixture(autouse=True)
def no_claude(monkeypatch):
    """Tests must never send anything to Claude, whatever .env says."""

    def refuse():
        raise AssertionError("a test tried to call Claude")

    monkeypatch.setattr(settings, "letter_writer", "local")
    monkeypatch.setattr(claude, "command", refuse)


@pytest.fixture(scope="session")
def engine():
    with psycopg.connect("dbname=postgres", autocommit=True) as admin:
        if not admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,)
        ).fetchone():
            admin.execute(f"CREATE DATABASE {TEST_DB}")
    url = f"postgresql+psycopg:///{TEST_DB}"
    config = Config(BACKEND / "alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def sessions(engine):
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        assert connection.scalar(text("SELECT current_database()")) == TEST_DB
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    return sessionmaker(engine, expire_on_commit=False)
