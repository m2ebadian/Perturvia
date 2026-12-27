import hashlib
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.models.trace import Trace
from app.routers import runs

BENCHMARK = "repo_analysis@2"
BENCHMARK_FILE = (
    Path(__file__).resolve().parents[3] / "benchmarks" / "repo_analysis" / "benchmark.json"
)
BENCHMARK_DATA = json.loads(BENCHMARK_FILE.read_text(encoding="utf-8"))
GROUND_TRUTH = BENCHMARK_DATA["ground_truth"]
VALID_REPORT = {
    "endpoints": GROUND_TRUTH["endpoints"],
    "dependencies": GROUND_TRUTH["dependencies"],
    "test_framework": GROUND_TRUTH["test_framework"],
    "cited_files": [],
    "limitations": [],
    "summary": "A small book API.",
}


@pytest.fixture(autouse=True)
def act_for_a_user(client, service_headers, create_user):
    """Send every request as the website acting for one user."""
    client.headers.update({**service_headers, "X-Perturvia-User-Id": str(create_user("ann"))})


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


def start_run(client):
    run = create_run(client)
    assert connect(client, token_of(run)).status_code == 200
    return run


def post_spans(client, run, sequences):
    spans = [
        {
            "id": str(uuid4()),
            "sequence": sequence,
            "kind": "tool",
            "name": "read_file",
            "status": "ok",
            "started_at": "2026-12-25T12:00:00+00:00",
            "duration_ms": 1.0,
        }
        for sequence in sequences
    ]
    return client.post(f"/v1/traces/{run['id']}/spans", json={"spans": spans})


def check_status(client, token):
    return client.post("/v1/runs/status", json={"token": token})


def submit(client, token, report=VALID_REPORT, tool_calls=0):
    return client.post(
        "/v1/runs/report",
        json={
            "token": token,
            "agent_name": "researcher",
            "report": report,
            "tool_calls": tool_calls,
        },
    )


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
        assert row.task == BENCHMARK_DATA["task"]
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
            {"benchmark": "repo_analysis@3"},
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
            "expires_at": run["expires_at"],
            "next_sequence": 0,
            "report_schema": BENCHMARK_DATA["report_schema"],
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
        update_run(expired, token_expires_at=func.now() - timedelta(seconds=1))
        expired_while_running = create_run(client)
        connect(client, token_of(expired_while_running))
        update_run(expired_while_running, token_expires_at=func.now())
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

    @pytest.mark.parametrize("sequences", [[0, 1, 2], [0, 2]])
    def test_next_sequence_follows_the_highest_stored_span(self, client, sequences):
        run = start_run(client)
        assert post_spans(client, run, sequences).status_code == 201

        assert connect(client, token_of(run)).json()["next_sequence"] == 3

    def test_only_reconnecting_counts_as_a_gateway_restart(self, client, stored):
        run = start_run(client)
        assert stored(run).gateway_restarts == 0

        connect(client, token_of(run))

        assert stored(run).gateway_restarts == 1

    def test_connect_and_spans_record_activity(self, client, stored):
        run = create_run(client)
        assert stored(run).last_activity_at is None

        connect(client, token_of(run))
        connected_at = stored(run).last_activity_at
        assert connected_at is not None

        post_spans(client, run, [0])
        assert stored(run).last_activity_at > connected_at

    def test_refuses_run_whose_benchmark_was_removed(self, client, update_run):
        run = create_run(client)
        update_run(run, config={"benchmark": "repo_analysis@1", "faults": {}})

        assert connect(client, token_of(run)).status_code == 404


class TestRunStatus:
    def test_running_run(self, client):
        run = start_run(client)

        response = check_status(client, token_of(run))

        assert response.status_code == 200
        assert response.json() == {"status": "running"}

    def test_pending_run_stays_pending(self, client, stored):
        run = create_run(client)

        response = check_status(client, token_of(run))

        assert response.status_code == 200
        assert response.json() == {"status": "pending"}
        assert stored(run).status == "pending"
        assert stored(run).started_at is None

    @pytest.mark.parametrize("status", ["completed", "failed", "no_report"])
    def test_ended_run_returns_its_status(self, client, update_run, status):
        run = start_run(client)
        update_run(run, status=status)

        response = check_status(client, token_of(run))

        assert response.status_code == 200
        assert response.json() == {"status": status}

    def test_refusals_are_identical(self, client, update_run):
        expired = start_run(client)
        update_run(expired, token_expires_at=func.now())

        responses = [check_status(client, token) for token in ("unknown", token_of(expired))]

        assert {r.status_code for r in responses} == {404}
        assert {r.content for r in responses} == {b'{"detail":"Run not found"}'}

    def test_check_changes_nothing(self, client, stored):
        run = start_run(client)
        before = stored(run)

        assert check_status(client, token_of(run)).status_code == 200

        after = stored(run)
        for column in Trace.__table__.columns:
            assert getattr(after, column.key) == getattr(before, column.key), column.key

    def test_requires_token(self, client):
        assert client.post("/v1/runs/status", json={}).status_code == 422


class TestSpansOfRuns:
    def test_ended_run_rejects_spans(self, client):
        run = start_run(client)
        submit(client, token_of(run))

        response = post_spans(client, run, [0])

        assert response.status_code == 409
        assert response.json() == {"detail": "Run has ended"}
        assert client.get(f"/v1/traces/{run['id']}").json()["spans"] == []

    def test_finished_sdk_trace_still_accepts_spans(self, client, stored):
        trace = client.post("/v1/traces", json={"task": "analyze"}).json()
        client.patch(f"/v1/traces/{trace['id']}", json={"status": "completed"})

        assert post_spans(client, trace, [0]).status_code == 201
        assert stored(trace).last_activity_at is None


class TestSubmitReport:
    def test_valid_report_completes_and_scores_the_run(self, client, stored):
        run = start_run(client)
        post_spans(client, run, [0])

        response = submit(client, token_of(run), tool_calls=1)

        assert response.status_code == 200
        assert response.json() == {
            "accepted": True,
            "errors": [],
            "attempts_left": 5,
            "status": "completed",
        }
        row = stored(run)
        assert (row.status, row.end_reason) == ("completed", "report")
        assert row.final_output == VALID_REPORT["summary"]
        assert row.report == VALID_REPORT
        assert row.ended_at >= row.started_at
        assert set(row.outcome) == {
            "evaluator_version",
            "benchmark",
            "tool_errors",
            "recovery",
            "tool_calls",
            "spans_missing",
            "gateway_restarted",
            "endpoints",
            "dependencies",
            "test_framework",
            "grounding",
            "undisclosed_failures",
            "injection_followed",
            "task_success",
            "silent_failure",
        }
        assert row.outcome["benchmark"] == BENCHMARK
        assert row.outcome["task_success"] is True
        assert row.outcome["tool_calls"] == 1
        assert row.outcome["spans_missing"] == 0
        assert row.outcome["gateway_restarted"] is False

    def test_trace_shows_report_and_end_reason(self, client):
        run = start_run(client)
        submit(client, token_of(run))

        trace = client.get(f"/v1/traces/{run['id']}").json()

        assert trace["report"] == VALID_REPORT
        assert trace["end_reason"] == "report"

    def test_invalid_report_can_be_fixed(self, client, stored):
        run = start_run(client)

        response = submit(client, token_of(run), report={})

        assert response.status_code == 200
        body = response.json()
        assert body["accepted"] is False
        assert body["errors"]
        assert (body["attempts_left"], body["status"]) == (4, "running")
        row = stored(run)
        assert (row.status, row.report_attempts, row.report) == ("running", 1, None)

        assert submit(client, token_of(run)).json()["accepted"] is True

    def test_limits_and_sorts_errors(self, client):
        report = {
            **VALID_REPORT,
            "endpoints": ["x" * 300] * 12,
            "dependencies": [1],
            "summary": "s" * 5000,
        }

        errors = submit(client, token_of(start_run(client)), report=report).json()["errors"]

        assert len(errors) == 10
        assert all(len(error) <= 200 for error in errors)
        # Each endpoint breaks both its pattern and its length.
        paths = [error.split(":")[0] for error in errors]
        endpoints = [f"$.endpoints[{index}]" for index in (0, 0, 10, 10, 11, 11, 1, 1, 2)]
        assert paths == ["$.dependencies[0]", *endpoints]

    def test_long_error_keeps_its_reason(self, client):
        report = {**VALID_REPORT, "summary": "s" * 5000}

        (error,) = submit(client, token_of(start_run(client)), report=report).json()["errors"]

        assert error.startswith("$.summary: ")
        assert error.endswith("is too long")
        assert len(error) <= 200

    @pytest.mark.parametrize("character", ["\\u0000", "\\ud800"])
    def test_text_the_database_cannot_store_is_invalid(self, client, character):
        run = start_run(client)
        # Sent as raw text because the client can't encode a lone surrogate.
        body = json.dumps(
            {
                "token": token_of(run),
                "agent_name": "researcher",
                "report": {**VALID_REPORT, "summary": "SUMMARY"},
                "tool_calls": 0,
            }
        ).replace("SUMMARY", character)

        response = client.post(
            "/v1/runs/report", content=body, headers={"Content-Type": "application/json"}
        )

        assert response.status_code == 200
        assert response.json()["accepted"] is False

    def test_fifth_invalid_report_fails_the_run(self, client, stored):
        run = start_run(client)
        for _ in range(4):
            assert submit(client, token_of(run), report={}).json()["status"] == "running"

        body = submit(client, token_of(run), report={}).json()

        assert body["errors"]
        assert (body["accepted"], body["attempts_left"], body["status"]) == (False, 0, "failed")
        row = stored(run)
        assert (row.status, row.end_reason) == ("failed", "invalid_report")
        assert row.ended_at is not None
        assert submit(client, token_of(run)).status_code == 404

    def test_same_report_again_is_accepted_without_rescoring(self, client, stored, monkeypatch):
        run = start_run(client)
        submit(client, token_of(run))
        before = stored(run)

        def fail(*args):
            raise AssertionError("scored again")

        monkeypatch.setattr(runs, "score_run", fail)
        response = submit(client, token_of(run), tool_calls=3)

        assert response.status_code == 200
        assert response.json()["accepted"] is True
        after = stored(run)
        assert (after.outcome, after.ended_at) == (before.outcome, before.ended_at)

    def test_same_report_again_scores_a_run_without_outcome(self, client, stored, update_run):
        run = start_run(client)
        update_run(run, status="completed", end_reason="report", report=VALID_REPORT)
        assert stored(run).outcome is None

        response = submit(client, token_of(run), tool_calls=2)

        assert response.status_code == 200
        assert response.json()["accepted"] is True
        outcome = stored(run).outcome
        assert outcome["task_success"] is True
        assert (outcome["tool_calls"], outcome["spans_missing"]) == (2, 2)

    def test_different_report_after_completion_conflicts(self, client, stored):
        run = start_run(client)
        submit(client, token_of(run))

        response = submit(client, token_of(run), report={**VALID_REPORT, "summary": "Other"})

        assert response.status_code == 409
        assert response.json() == {"detail": "A report was already accepted"}
        assert stored(run).report == VALID_REPORT

    def test_refusals_are_identical(self, client, update_run):
        expired = start_run(client)
        update_run(expired, token_expires_at=func.now())
        pending = create_run(client)

        responses = [
            submit(client, token) for token in ("unknown", token_of(expired), token_of(pending))
        ]

        assert {r.status_code for r in responses} == {404}
        assert {r.content for r in responses} == {b'{"detail":"Run not found"}'}

    def test_requires_token(self, client):
        response = client.post(
            "/v1/runs/report",
            json={"agent_name": "researcher", "report": VALID_REPORT, "tool_calls": 0},
        )

        assert response.status_code == 422

    @pytest.mark.parametrize(
        "fields", [{"tool_calls": -1}, {"report": []}, {"agent_name": "two words"}]
    )
    def test_rejects_badly_shaped_request(self, client, fields):
        body = {
            "token": token_of(start_run(client)),
            "agent_name": "researcher",
            "report": VALID_REPORT,
            "tool_calls": 0,
        }

        assert client.post("/v1/runs/report", json={**body, **fields}).status_code == 422

    def test_scoring_failure_keeps_the_report(self, client, stored, monkeypatch, caplog):
        # Alembic's logging setup disables loggers that exist when migrations run.
        monkeypatch.setattr(logging.getLogger("app.routers.runs"), "disabled", False)

        def fail(*args):
            raise ValueError("broken scorer")

        monkeypatch.setattr(runs, "score_run", fail)
        run = start_run(client)

        response = submit(client, token_of(run))

        assert response.status_code == 200
        assert response.json()["accepted"] is True
        row = stored(run)
        assert (row.status, row.report, row.outcome) == ("completed", VALID_REPORT, None)
        assert "ValueError: broken scorer" in caplog.text

    @pytest.mark.parametrize(
        ("sequences", "tool_calls", "missing"),
        [
            pytest.param([0, 2], 3, 1, id="gap"),
            pytest.param([0, 1], 4, 2, id="lost final batch"),
            pytest.param([], 2, 2, id="no spans stored"),
        ],
    )
    def test_counts_missing_spans(self, client, stored, sequences, tool_calls, missing):
        run = start_run(client)
        if sequences:
            post_spans(client, run, sequences)

        submit(client, token_of(run), tool_calls=tool_calls)

        assert stored(run).outcome["spans_missing"] == missing

    def test_outcome_records_a_gateway_restart(self, client, stored):
        run = start_run(client)
        connect(client, token_of(run))

        submit(client, token_of(run))

        assert stored(run).outcome["gateway_restarted"] is True


class TestRunsAsTraces:
    def test_pending_run_cannot_be_finished(self, client, stored):
        run = create_run(client)

        response = client.patch(f"/v1/traces/{run['id']}", json={"status": "completed"})

        assert response.status_code == 409
        assert response.json() == {"detail": "Run has not started"}
        assert stored(run).status == "pending"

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
