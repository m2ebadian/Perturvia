from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

API_DIR = Path(__file__).resolve().parent.parent
BEFORE_RUNS = "ffd3af9f5dbc"
RUNS = "b4c1d7e20f36"
REPORTS = "6b6427ab4f6e"

STARTED_AT = datetime(2026, 11, 11, 21, 0, tzinfo=UTC)
CREATED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def migrate(db_engine, db_session_factory, monkeypatch):
    """Move the test database between revisions, and return it to head afterwards."""
    url = db_engine.url.render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(API_DIR / "alembic.ini"))

    yield lambda direction, revision: getattr(command, direction)(config, revision)

    with db_engine.begin() as connection:
        connection.execute(text("TRUNCATE spans, traces"))
    command.upgrade(config, "head")


def insert_trace(engine, **values):
    columns = ", ".join(values)
    params = ", ".join(f":{name}" for name in values)
    with engine.begin() as connection:
        connection.execute(text(f"INSERT INTO traces ({columns}) VALUES ({params})"), values)


def read_traces(engine, columns):
    with engine.connect() as connection:
        rows = connection.execute(text(f"SELECT task, {columns} FROM traces"))
        return {row.task: tuple(row)[1:] for row in rows}


def table_definition(engine):
    """Columns, constraints and indexes of traces, to compare schemas."""
    with engine.connect() as connection:
        columns = connection.execute(
            text(
                "SELECT column_name, data_type, is_nullable, column_default"
                " FROM information_schema.columns WHERE table_name = 'traces' ORDER BY 1"
            )
        ).all()
        constraints = connection.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE conrelid = 'traces'::regclass ORDER BY 1"
            )
        ).all()
        indexes = connection.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'traces' ORDER BY 1")
        ).all()
    return columns, constraints, indexes


def test_upgrade_keeps_rows_and_backfills_created_at(db_engine, migrate):
    migrate("downgrade", BEFORE_RUNS)
    for status in ("running", "completed", "failed"):
        insert_trace(db_engine, task=status, status=status, started_at=STARTED_AT)

    migrate("upgrade", RUNS)

    rows = read_traces(db_engine, "status, started_at, created_at, token_hash, token_expires_at")
    assert rows == {
        status: (status, STARTED_AT, STARTED_AT, None, None)
        for status in ("running", "completed", "failed")
    }


def test_downgrade_keeps_rows_and_maps_new_statuses(db_engine, migrate):
    for status in ("pending", "no_report", "expired"):
        insert_trace(
            db_engine, task=status, status=status, created_at=CREATED_AT, token_hash=status
        )
    insert_trace(db_engine, task="sdk", status="completed", started_at=STARTED_AT)

    migrate("downgrade", BEFORE_RUNS)

    assert read_traces(db_engine, "status, started_at") == {
        "pending": ("running", CREATED_AT),
        "no_report": ("failed", CREATED_AT),
        "expired": ("failed", CREATED_AT),
        "sdk": ("completed", STARTED_AT),
    }


def test_downgrade_restores_the_previous_schema(db_engine, migrate):
    with db_engine.begin() as connection:
        connection.execute(text("TRUNCATE spans, traces"))
    migrate("downgrade", "7520efb8fdba")
    migrate("upgrade", BEFORE_RUNS)
    original = table_definition(db_engine)

    migrate("upgrade", RUNS)
    migrate("downgrade", BEFORE_RUNS)

    assert table_definition(db_engine) == original


def test_report_columns_upgrade_and_downgrade_keep_rows(db_engine, migrate):
    migrate("downgrade", RUNS)
    original = table_definition(db_engine)
    insert_trace(db_engine, task="sdk", status="completed", started_at=STARTED_AT)

    migrate("upgrade", REPORTS)

    columns = "report, report_attempts, end_reason, last_activity_at, gateway_restarts"
    assert read_traces(db_engine, columns) == {"sdk": (None, 0, None, None, 0)}

    migrate("downgrade", RUNS)

    assert table_definition(db_engine) == original
    assert read_traces(db_engine, "status, started_at") == {"sdk": ("completed", STARTED_AT)}


def test_unknown_end_reason_is_rejected(db_engine, migrate):
    with pytest.raises(IntegrityError, match="ck_traces_end_reason"):
        insert_trace(db_engine, task="run", status="failed", end_reason="bored")


def test_models_match_migrations(migrate):
    # Raises if autogenerate would create a new migration.
    command.check(Config(str(API_DIR / "alembic.ini")))
