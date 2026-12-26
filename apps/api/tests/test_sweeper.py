import asyncio
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import main
from app import sweeper
from app.models.trace import Trace
from app.sweeper import end_inactive_runs, inactive_after, run_sweeper, sweeper_enabled

LIMIT = timedelta(minutes=10)
HOUR = timedelta(hours=1)


@pytest.fixture
def db(db_session_factory):
    with db_session_factory() as session:
        yield session


def add_run(db, status, inactive_for=None, expires_in=HOUR, token_hash="hash"):
    """Store a run whose times are relative to the database clock."""
    db.add(
        Trace(
            task="analyze",
            status=status,
            token_hash=token_hash,
            token_expires_at=func.now() + expires_in,
            last_activity_at=None if inactive_for is None else func.now() - inactive_for,
        )
    )
    db.commit()


def read_run(db):
    return db.execute(select(Trace.status, Trace.end_reason, Trace.ended_at)).one()


@pytest.mark.parametrize(
    ("status", "inactive_for", "expires_in", "expected"),
    [
        pytest.param(
            "running", LIMIT + timedelta(minutes=1), HOUR, ("no_report", "inactive"), id="inactive"
        ),
        pytest.param(
            "running", timedelta(0), -HOUR, ("no_report", "token_expired"), id="running expired"
        ),
        pytest.param("pending", None, -HOUR, ("expired", "token_expired"), id="pending expired"),
    ],
)
def test_ends_run_once(db, status, inactive_for, expires_in, expected):
    add_run(db, status, inactive_for, expires_in)

    assert end_inactive_runs(db, LIMIT) == 1

    run = read_run(db)
    assert (run.status, run.end_reason) == expected
    assert run.ended_at is not None
    assert end_inactive_runs(db, LIMIT) == 0


@pytest.mark.parametrize(
    ("status", "inactive_for", "expires_in"),
    [
        pytest.param("running", timedelta(minutes=1), HOUR, id="recently active"),
        pytest.param("completed", 2 * HOUR, -HOUR, id="completed"),
        pytest.param("pending", None, HOUR, id="pending"),
    ],
)
def test_leaves_other_runs_alone(db, status, inactive_for, expires_in):
    add_run(db, status, inactive_for, expires_in)

    assert end_inactive_runs(db, LIMIT) == 0
    assert read_run(db) == (status, None, None)


def test_leaves_sdk_traces_alone(db):
    add_run(db, "running", inactive_for=2 * HOUR, token_hash=None)

    assert end_inactive_runs(db, LIMIT) == 0


def test_returns_number_of_ended_runs(db):
    add_run(db, "running", inactive_for=HOUR, token_hash="first")
    add_run(db, "pending", expires_in=-HOUR, token_hash="second")
    add_run(db, "running", inactive_for=timedelta(0), token_hash="third")

    assert end_inactive_runs(db, LIMIT) == 2


def test_loop_continues_after_an_error(monkeypatch):
    calls = []

    def sweep(limit):
        calls.append(limit)
        if len(calls) == 1:
            raise RuntimeError("database is down")
        raise asyncio.CancelledError  # Stops the loop.

    monkeypatch.setattr(sweeper, "_sweep", sweep)
    monkeypatch.setattr(sweeper, "SWEEP_INTERVAL_S", 0)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_sweeper(LIMIT))

    assert calls == [LIMIT, LIMIT]


@pytest.mark.parametrize(("setting", "started"), [("false", False), ("true", True)])
def test_api_starts_the_sweeper_only_when_enabled(monkeypatch, setting, started):
    limits = []

    async def record_start(limit):
        limits.append(limit)

    # Replaced, so the real loop never runs here.
    monkeypatch.setattr(main, "run_sweeper", record_start)
    monkeypatch.setenv("PERTURVIA_SWEEPER_ENABLED", setting)
    monkeypatch.setenv("PERTURVIA_INACTIVE_AFTER_S", "30")

    with TestClient(main.app) as client:
        assert client.get("/health").status_code == 200

    assert limits == ([timedelta(seconds=30)] if started else [])


def test_shutdown_waits_for_the_sweeper(monkeypatch):
    events = []

    async def sweep_until_cancelled(limit):
        events.append("started")
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.05)
            events.append("stopped")

    monkeypatch.setattr(main, "run_sweeper", sweep_until_cancelled)
    monkeypatch.setenv("PERTURVIA_SWEEPER_ENABLED", "true")

    async def run_lifespan():
        async with main.lifespan(main.app):
            await asyncio.sleep(0)
        events.append("shut down")

    asyncio.run(run_lifespan())

    assert events == ["started", "stopped", "shut down"]


def test_settings_have_defaults(monkeypatch):
    monkeypatch.delenv("PERTURVIA_SWEEPER_ENABLED")
    monkeypatch.delenv("PERTURVIA_INACTIVE_AFTER_S", raising=False)

    assert sweeper_enabled()
    assert inactive_after() == timedelta(minutes=10)


@pytest.mark.parametrize("value", ["0", "-1", "nan", "soon"])
def test_rejects_invalid_inactive_after(monkeypatch, value):
    monkeypatch.setenv("PERTURVIA_INACTIVE_AFTER_S", value)

    with pytest.raises(ValueError):
        inactive_after()
