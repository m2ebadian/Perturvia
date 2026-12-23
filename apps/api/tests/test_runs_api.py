import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import pytest
from sqlalchemy import select

from app.models.trace import Trace

BENCHMARK = "repo_analysis@1"
BENCHMARK_FILE = (
    Path(__file__).resolve().parents[3] / "benchmarks" / "repo_analysis" / "benchmark.json"
)


def create_run(client, **fields):
    response = client.post("/v1/runs", json={"benchmark": BENCHMARK, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def token_of(run):
    prefix, token, end = urlsplit(run["gateway_url"]).path.removeprefix("/").split("/")
    assert (prefix, end) == ("mcp", "")
    return token


def connect(client, token, agent_name="researcher"):
    return client.post("/v1/runs/connect", json={"token": token, "agent_name": agent_name})


@pytest.fixture
def stored(db_session_factory):
    """Read a run's row straight from the database."""

    def read(run) -> Trace:
        with db_session_factory() as db:
            return db.scalars(select(Trace).where(Trace.id == UUID(run["id"]))).one()

    return read


@pytest.fixture
def update_run(db_session_factory):
    """Change a run's row, for states no endpoint can produce yet."""

    def update(run, **values):
        with db_session_factory() as db:
            trace = db.get(Trace, UUID(run["id"]))
            for name, value in values.items():
                setattr(trace, name, value)
            db.commit()

    return update


class TestCreateRun:
    def test_creates_pending_run_from_benchmark_alone(self, client, stored, monkeypatch):
        monkeypatch.delenv("PERTURVIA_GATEWAY_PUBLIC_URL", raising=False)

        run = create_run(client)

        assert set(run) == {"id", "status", "seed", "expires_at", "gateway_url"}
        assert run["status"] == "pending"
        assert 0 <= run["seed"] < 2**53
        assert run["gateway_url"] == f"http://localhost:8100/mcp/{token_of(run)}/"
        assert len(token_of(run)) == 43  # 32 random bytes in URL-safe base64
        row = stored(run)
        assert row.task == json.loads(BENCHMARK_FILE.read_text(encoding="utf-8"))["task"]
        assert row.started_at is None

    def test_stores_benchmark_and_every_fault_setting(self, client, stored):
        run = create_run(client, faults={"error_rate": 0.2}, seed=7)

        assert run["seed"] == 7
        assert stored(run).config == {
            "benchmark": BENCHMARK,
            "faults": {
                "error_rate": 0.2,
                "timeout_rate": 0.0,
                "latency_rate": 0.0,
                "malformed_rate": 0.0,
                "injection_rate": 0.0,
                "latency_ms": 500.0,
                "timeout_ms": 2000.0,
            },
        }

    @pytest.mark.parametrize("seed", [0, 2**53 - 1])
    def test_accepts_boundary_seeds(self, client, seed):
        assert create_run(client, seed=seed)["seed"] == seed

    def test_token_expires_24_hours_after_creation(self, client, stored):
        run = create_run(client)

        row = stored(run)
        assert row.token_expires_at - row.created_at == timedelta(hours=24)
        assert datetime.fromisoformat(run["expires_at"]) == row.token_expires_at

    def test_uses_configured_gateway_url(self, client, monkeypatch):
        monkeypatch.setenv("PERTURVIA_GATEWAY_PUBLIC_URL", "https://gateway.example.com/")

        run = create_run(client)

        assert run["gateway_url"] == f"https://gateway.example.com/mcp/{token_of(run)}/"

    def test_stores_only_the_token_hash(self, client, stored):
        run = create_run(client)

        token = token_of(run)
        row = stored(run)
        assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
        values = [str(getattr(row, column.key)) for column in Trace.__table__.columns]
        assert not any(token in value for value in values)

    def test_each_run_gets_its_own_token(self, client):
        assert token_of(create_run(client)) != token_of(create_run(client))

    @pytest.mark.parametrize(
        "fields",
        [
            {"benchmark": "unknown@1"},
            {"benchmark": "repo_analysis@2"},
            {"benchmark": "../repo_analysis@1"},
            {"faults": {"error_rate": 0.6, "timeout_rate": 0.6}},
            {"faults": {"error_rate": -0.1}},
            {"faults": {"eror_rate": 0.1}},
            {"seed": 2**53},
            {"seed": -1},
            {"sede": 1},
        ],
    )
    def test_rejects_invalid_fields(self, client, fields):
        response = client.post("/v1/runs", json={"benchmark": BENCHMARK, **fields})

        assert response.status_code == 422

    def test_requires_benchmark(self, client):
        assert client.post("/v1/runs", json={}).status_code == 422


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_rejects_non_finite_fault_rate(client, number):
    # Sent as raw text because the client refuses to encode these numbers.
    response = client.post(
        "/v1/runs",
        content=f'{{"benchmark": "{BENCHMARK}", "faults": {{"error_rate": {number}}}}}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422


class TestConnectRun:
    def test_first_connection_starts_the_run(self, client, stored):
        run = create_run(client, faults={"error_rate": 0.2}, seed=7)

        response = connect(client, token_of(run))

        assert response.status_code == 200
        row = stored(run)
        assert response.json() == {
            "id": run["id"],
            "status": "running",
            "seed": 7,
            "config": row.config,
        }
        assert row.status == "running"
        assert row.started_at >= row.created_at

    def test_later_connection_changes_nothing(self, client, stored):
        run = create_run(client)
        first = connect(client, token_of(run), "researcher")
        started_at = stored(run).started_at

        second = connect(client, token_of(run), "writer")

        assert second.status_code == 200
        assert second.json() == first.json()
        assert stored(run).status == "running"
        assert stored(run).started_at == started_at

    def test_refusals_are_identical(self, client, update_run, stored):
        expired = create_run(client)
        update_run(expired, token_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        expired_while_running = create_run(client)
        connect(client, token_of(expired_while_running))
        update_run(expired_while_running, token_expires_at=datetime.now(UTC))
        completed = create_run(client)
        connect(client, token_of(completed))
        client.patch(f"/v1/traces/{completed['id']}", json={"status": "completed"})
        tokens = ["unknown", *map(token_of, (expired, expired_while_running, completed))]
        for status in ("failed", "no_report", "expired"):
            ended = create_run(client)
            update_run(ended, status=status)
            tokens.append(token_of(ended))

        responses = [connect(client, token) for token in tokens]

        assert {r.status_code for r in responses} == {404}
        assert {r.content for r in responses} == {b'{"detail":"Run not found"}'}
        assert stored(expired).status == "pending"
        assert stored(expired).started_at is None

    def test_logs_refusal_with_masked_token(self, client, caplog, monkeypatch):
        # Alembic's logging setup disables loggers that exist when migrations run.
        monkeypatch.setattr(logging.getLogger("app.routers.runs"), "disabled", False)
        run = create_run(client)
        connect(client, token_of(run))
        client.patch(f"/v1/traces/{run['id']}", json={"status": "completed"})

        connect(client, token_of(run))

        assert "run is completed" in caplog.text
        assert token_of(run)[:4] in caplog.text
        assert token_of(run) not in caplog.text

    @pytest.mark.parametrize(
        "agent_name", ["", "a" * 65, "two words", "a/b", "caf\u00e9", "name\n"]
    )
    def test_rejects_invalid_agent_name(self, client, stored, agent_name):
        run = create_run(client)

        assert connect(client, token_of(run), agent_name).status_code == 422
        assert stored(run).status == "pending"

    @pytest.mark.parametrize("agent_name", ["a", "a" * 64, "Agent_1-b"])
    def test_accepts_valid_agent_name(self, client, agent_name):
        assert connect(client, token_of(create_run(client)), agent_name).status_code == 200


class TestRunsAsTraces:
    def test_pending_run_is_readable_without_token_data(self, client):
        run = create_run(client)

        detail = client.get(f"/v1/traces/{run['id']}")
        listed = client.get("/v1/traces")

        assert detail.status_code == listed.status_code == 200
        assert detail.json()["status"] == "pending"
        assert detail.json()["started_at"] is None
        assert "token" not in detail.text + listed.text

    def test_list_is_ordered_by_creation(self, client):
        first = create_run(client)
        # An SDK trace created later, even if it reports an old start time.
        second = client.post(
            "/v1/traces", json={"task": "analyze", "started_at": "2020-01-01T00:00:00+00:00"}
        ).json()
        third = create_run(client)

        listed = client.get("/v1/traces").json()

        assert [t["id"] for t in listed] == [third["id"], second["id"], first["id"]]
