"""Every write needs a key, and only the right key works."""

from urllib.parse import urlsplit
from uuid import UUID, uuid4

import pytest

from app.models.trace import Trace

INVALID_KEY = {"detail": "Invalid API key"}
NOT_FOUND = {"detail": "Trace not found"}


@pytest.fixture
def sdk_trace(client, ann):
    """The id of a trace that Ann's own agent sent."""
    response = client.post("/v1/traces", json={"task": "analyze"}, headers=ann)
    assert response.status_code == 201
    return response.json()["id"]


@pytest.fixture
def gateway_run(client, ann, service_headers):
    """The id and token of Ann's run, which an agent has connected to."""
    run = client.post("/v1/runs", json={"benchmark": "repo_analysis@2"}, headers=ann).json()
    token = urlsplit(run["gateway_url"]).path.split("/")[2]
    connected = client.post(
        "/v1/runs/connect", json=token_body("connect", token), headers=service_headers
    )
    assert connected.status_code == 200
    return run["id"], token


@pytest.fixture
def stored(db_session_factory):
    """Read every column of a trace straight from the database."""

    def read(trace_id: str) -> dict:
        with db_session_factory() as db:
            trace = db.get_one(Trace, UUID(trace_id))
            return {column.key: getattr(trace, column.key) for column in Trace.__table__.columns}

    return read


def token_body(endpoint, token):
    """A valid body for one of the endpoints that take a run token."""
    if endpoint == "status":
        return {"token": token}
    body = {"token": token, "agent_name": "researcher"}
    if endpoint == "report":
        body |= {"report": {}, "tool_calls": 0}
    return body


def finish(client, trace_id, headers=None):
    return client.patch(f"/v1/traces/{trace_id}", json={"status": "completed"}, headers=headers)


def set_outcome(client, trace_id, headers=None):
    return client.put(
        f"/v1/traces/{trace_id}/outcome", json={"task_success": True}, headers=headers
    )


def post_span(client, trace_id, headers=None):
    span = {
        "id": str(uuid4()),
        "sequence": 0,
        "kind": "tool",
        "name": "read_file",
        "status": "ok",
        "started_at": "2026-12-27T12:00:00+00:00",
        "duration_ms": 1.0,
    }
    return client.post(f"/v1/traces/{trace_id}/spans", json={"spans": [span]}, headers=headers)


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


LEGACY_TRACE = {
    "run_id": str(uuid4()),
    "tool_name": "echo",
    "arguments": {},
    "status": "success",
    "duration_ms": 1.0,
    "started_at": "2026-12-27T12:00:00+00:00",
}


class TestTraces:
    @pytest.mark.parametrize(
        ("path", "body"), [("/v1/traces", {"task": "analyze"}), ("/traces", LEGACY_TRACE)]
    )
    def test_creating_needs_a_key(self, client, path, body):
        response = client.post(path, json=body)

        assert response.status_code == 401
        assert response.json() == INVALID_KEY

    def test_personal_key_owns_the_trace(self, client, ann, personal_key, stored):
        headers = bearer(personal_key(ann))

        response = client.post("/v1/traces", json={"task": "analyze"}, headers=headers)

        assert response.status_code == 201
        owner = stored(response.json()["id"])["user_id"]
        assert str(owner) == ann["X-Perturvia-User-Id"]

    @pytest.mark.parametrize("write", [finish, set_outcome, post_span])
    def test_changing_needs_a_key(self, client, sdk_trace, stored, write):
        before = stored(sdk_trace)

        response = write(client, sdk_trace)

        assert response.status_code == 401
        assert response.json() == INVALID_KEY
        assert stored(sdk_trace) == before

    @pytest.mark.parametrize("write", [finish, set_outcome])
    def test_another_users_trace_looks_unknown(
        self, client, bob, sdk_trace, gateway_run, stored, write
    ):
        run_id, _ = gateway_run
        before = stored(sdk_trace), stored(run_id)

        responses = [write(client, id, bob) for id in (sdk_trace, run_id, uuid4())]

        assert [r.status_code for r in responses] == [404, 404, 404]
        assert [r.json() for r in responses] == [NOT_FOUND] * 3
        assert (stored(sdk_trace), stored(run_id)) == before

    @pytest.mark.parametrize(
        ("write", "message"),
        [
            (finish, "Gateway runs end with submit_report"),
            (set_outcome, "Gateway runs are scored by Perturvia"),
        ],
    )
    def test_owner_cannot_change_a_gateway_run(
        self, client, ann, gateway_run, stored, write, message
    ):
        run_id, _ = gateway_run
        before = stored(run_id)

        response = write(client, run_id, ann)

        assert response.status_code == 409
        assert response.json() == {"detail": message}
        assert stored(run_id) == before


class TestSpans:
    def test_gateway_sends_spans_only_to_gateway_runs(
        self, client, service_headers, gateway_run, sdk_trace
    ):
        run_id, _ = gateway_run

        assert post_span(client, run_id, service_headers).status_code == 201
        for trace_id in (sdk_trace, uuid4()):
            response = post_span(client, trace_id, service_headers)
            assert response.status_code == 404
            assert response.json() == NOT_FOUND

    def test_owner_sends_spans_only_to_sdk_traces(
        self, client, ann, personal_key, gateway_run, sdk_trace, stored
    ):
        run_id, _ = gateway_run
        headers = bearer(personal_key(ann))
        before = stored(run_id)

        assert post_span(client, sdk_trace, headers).status_code == 201
        response = post_span(client, run_id, headers)
        assert response.status_code == 409
        assert response.json() == {"detail": "Gateway runs take spans only from the gateway"}
        # It would otherwise count as activity and keep the run alive.
        assert stored(run_id) == before

    def test_another_user_gets_a_404(self, client, bob, personal_key, gateway_run, sdk_trace):
        run_id, _ = gateway_run
        headers = bearer(personal_key(bob))

        for trace_id in (sdk_trace, run_id):
            response = post_span(client, trace_id, headers)
            assert response.status_code == 404
            assert response.json() == NOT_FOUND


@pytest.mark.parametrize("endpoint", ["connect", "report", "status"])
class TestRunTokenEndpoints:
    def test_token_alone_is_not_enough(self, client, gateway_run, stored, endpoint):
        run_id, token = gateway_run
        before = stored(run_id)

        response = client.post(f"/v1/runs/{endpoint}", json=token_body(endpoint, token))

        assert response.status_code == 401
        assert response.json() == INVALID_KEY
        assert stored(run_id) == before

    def test_refuses_the_owners_personal_key(
        self, client, ann, personal_key, gateway_run, stored, endpoint
    ):
        run_id, token = gateway_run
        before = stored(run_id)

        response = client.post(
            f"/v1/runs/{endpoint}",
            json=token_body(endpoint, token),
            headers=bearer(personal_key(ann)),
        )

        assert response.status_code == 403
        assert response.json() == {"detail": "This endpoint needs a service key"}
        assert stored(run_id) == before


class TestAgents:
    def test_only_writes_need_a_key(self, client, service_headers):
        refused = client.post("/agents", json={"name": "Agent"})
        # Agents have no owner, so a service acting for nobody can create one.
        created = client.post("/agents", json={"name": "Agent"}, headers=service_headers)

        assert refused.status_code == 401
        assert refused.json() == INVALID_KEY
        assert created.status_code == 201
        assert [agent["id"] for agent in client.get("/agents").json()] == [created.json()["id"]]
        assert client.get(f"/agents/{created.json()['id']}").status_code == 200
