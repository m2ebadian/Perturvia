"""Who a run belongs to, and who can see it."""

from uuid import UUID, uuid4

import pytest

from app.api_keys import create_personal_key
from app.models.trace import Trace
from app.models.user import User

NEW_RUN = {"benchmark": "repo_analysis@2"}
INVALID_KEY = {"detail": "Invalid API key"}


@pytest.fixture
def ann(create_user, service_headers):
    """The headers of a request from the website, acting for Ann."""
    return {**service_headers, "X-Perturvia-User-Id": str(create_user("ann"))}


@pytest.fixture
def bob(create_user, service_headers):
    """The headers of a request from the website, acting for Bob."""
    return {**service_headers, "X-Perturvia-User-Id": str(create_user("bob"))}


@pytest.fixture
def add_run(db_session_factory):
    """Save a run that belongs to the user in these headers, or to nobody."""

    def add(headers=None, is_public=False) -> str:
        user_id = None if headers is None else UUID(headers["X-Perturvia-User-Id"])
        with db_session_factory() as db:
            trace = Trace(task="analyze", user_id=user_id, is_public=is_public)
            db.add(trace)
            db.commit()
            return str(trace.id)

    return add


@pytest.fixture
def owner_of(db_session_factory):
    """Read a run's owner straight from the database."""

    def read(run_id: str) -> UUID | None:
        with db_session_factory() as db:
            return db.get_one(Trace, UUID(run_id)).user_id

    return read


@pytest.fixture
def personal_key(db_session_factory):
    """Create a personal key for the user in these headers."""

    def create(headers) -> str:
        user_id = UUID(headers["X-Perturvia-User-Id"])
        with db_session_factory() as db:
            _, key = create_personal_key(db, db.get_one(User, user_id), "laptop")
        return key

    return create


def listed_ids(client, headers=None):
    response = client.get("/v1/traces", headers=headers)
    assert response.status_code == 200
    return {trace["id"] for trace in response.json()}


class TestCreateRun:
    def test_personal_key_owns_the_run(self, client, ann, personal_key, owner_of):
        key = personal_key(ann)

        response = client.post("/v1/runs", json=NEW_RUN, headers={"Authorization": f"Bearer {key}"})

        assert response.status_code == 201
        assert owner_of(response.json()["id"]) == UUID(ann["X-Perturvia-User-Id"])

    def test_named_user_owns_the_run(self, client, ann, bob, owner_of):
        response = client.post("/v1/runs", json=NEW_RUN, headers=bob)

        assert response.status_code == 201
        assert owner_of(response.json()["id"]) == UUID(bob["X-Perturvia-User-Id"])

    def test_refuses_a_service_acting_for_nobody(self, client, service_headers):
        response = client.post("/v1/runs", json=NEW_RUN, headers=service_headers)

        assert response.status_code == 403

    def test_refuses_a_request_without_a_key(self, client):
        assert client.post("/v1/runs", json=NEW_RUN).status_code == 401


class TestReadRuns:
    def test_lists_public_runs_and_the_users_own(self, client, ann, bob, add_run):
        ann_private = add_run(ann)
        ann_public = add_run(ann, is_public=True)
        bob_private = add_run(bob)

        assert listed_ids(client) == {ann_public}
        assert listed_ids(client, ann) == {ann_public, ann_private}
        assert listed_ids(client, bob) == {ann_public, bob_private}

    def test_owner_can_read_a_private_run(self, client, ann, add_run):
        response = client.get(f"/v1/traces/{add_run(ann)}", headers=ann)

        assert response.status_code == 200
        assert response.json()["is_public"] is False

    def test_hidden_run_looks_like_an_unknown_one(self, client, ann, bob, add_run):
        run_id = add_run(ann)

        unknown = client.get(f"/v1/traces/{uuid4()}", headers=bob)
        assert unknown.status_code == 404
        for headers in (bob, None):
            hidden = client.get(f"/v1/traces/{run_id}", headers=headers)
            assert (hidden.status_code, hidden.text) == (404, unknown.text)

    def test_run_without_an_owner_is_seen_only_if_public(
        self, client, ann, service_headers, add_run
    ):
        private, public = add_run(), add_run(is_public=True)

        for headers in (None, ann, service_headers):
            assert listed_ids(client, headers) == {public}
            assert client.get(f"/v1/traces/{private}", headers=headers).status_code == 404
            assert client.get(f"/v1/traces/{public}", headers=headers).status_code == 200

    @pytest.mark.parametrize(
        "headers",
        [{"Authorization": "Bearer pvk_unknown"}, {"X-Perturvia-User-Id": str(uuid4())}],
        ids=["bad key", "user without a key"],
    )
    def test_broken_credentials_are_not_anonymous(self, client, add_run, headers):
        run_id = add_run(is_public=True)

        for path in ("/v1/traces", f"/v1/traces/{run_id}"):
            response = client.get(path, headers=headers)

            assert response.status_code == 401
            assert response.json() == INVALID_KEY


class TestMakeRunPublic:
    def test_owner_can_make_a_run_public(self, client, ann, add_run):
        run_id = add_run(ann)

        response = client.patch(f"/v1/runs/{run_id}", json={"is_public": True}, headers=ann)

        assert response.status_code == 200
        assert response.json()["id"] == run_id
        assert response.json()["is_public"] is True
        assert listed_ids(client) == {run_id}
        assert client.get(f"/v1/traces/{run_id}").status_code == 200

    def test_other_users_get_a_404(self, client, ann, bob, add_run):
        # Bob can see the public run, but still can't change it.
        for run_id in (add_run(ann), add_run(ann, is_public=True), str(uuid4())):
            response = client.patch(f"/v1/runs/{run_id}", json={"is_public": False}, headers=bob)

            assert response.status_code == 404
            assert response.json() == {"detail": "Run not found"}
        assert len(listed_ids(client)) == 1

    def test_refuses_the_owners_personal_key(self, client, ann, personal_key, add_run):
        run_id = add_run(ann)
        headers = {"Authorization": f"Bearer {personal_key(ann)}"}

        response = client.patch(f"/v1/runs/{run_id}", json={"is_public": True}, headers=headers)

        assert response.status_code == 403
        assert response.json() == {"detail": "This endpoint needs a service key"}
        assert listed_ids(client) == set()

    def test_refuses_a_request_without_a_key(self, client, ann, add_run):
        run_id = add_run(ann)

        assert client.patch(f"/v1/runs/{run_id}", json={"is_public": True}).status_code == 401
        assert listed_ids(client) == set()
