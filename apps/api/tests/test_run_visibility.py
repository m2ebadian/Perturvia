"""Who a run belongs to, and who can see it."""

from uuid import UUID, uuid4

import pytest

from app.models.trace import Trace

NEW_RUN = {"benchmark": "repo_analysis@2"}
INVALID_KEY = {"detail": "Invalid API key"}


@pytest.fixture(autouse=True)
def no_admins(monkeypatch):
    """Start without admins, whatever this machine has set."""
    monkeypatch.delenv("PERTURVIA_ADMIN_GITHUB_IDS", raising=False)


@pytest.fixture
def ann_is_admin(monkeypatch, no_admins):
    """Make Ann the only admin."""
    # The user fixtures use the name as the GitHub id.
    monkeypatch.setenv("PERTURVIA_ADMIN_GITHUB_IDS", "ann")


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


def listed_ids(client, headers=None, scope=None):
    params = {} if scope is None else {"scope": scope}
    response = client.get("/v1/traces", headers=headers, params=params)
    assert response.status_code == 200
    return {trace["id"] for trace in response.json()}


def flag_when_read(client, flag, run_id, headers=None):
    """Return the run's flag, after checking that the list and the detail agree."""
    listed = {trace["id"]: trace for trace in client.get("/v1/traces", headers=headers).json()}
    detail = client.get(f"/v1/traces/{run_id}", headers=headers).json()
    assert listed[run_id][flag] is detail[flag]
    return detail[flag]


def is_owner_when_read(client, run_id, headers=None):
    return flag_when_read(client, "is_owner", run_id, headers)


def can_publish_when_read(client, run_id, headers=None):
    return flag_when_read(client, "can_publish", run_id, headers)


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
    def test_admin_can_make_their_run_public_and_private_again(
        self, client, ann, ann_is_admin, add_run
    ):
        run_id = add_run(ann)

        response = client.patch(f"/v1/runs/{run_id}", json={"is_public": True}, headers=ann)

        assert response.status_code == 200
        assert response.json()["id"] == run_id
        assert response.json()["is_public"] is True
        assert listed_ids(client) == {run_id}
        assert client.get(f"/v1/traces/{run_id}").status_code == 200

        response = client.patch(f"/v1/runs/{run_id}", json={"is_public": False}, headers=ann)

        assert response.status_code == 200
        assert response.json()["is_public"] is False
        assert listed_ids(client) == set()

    @pytest.mark.parametrize("is_public", [True, False])
    def test_owner_who_is_not_an_admin_gets_a_403(
        self, client, bob, ann_is_admin, add_run, is_public
    ):
        run_id = add_run(bob, is_public=is_public)
        before = client.get(f"/v1/traces/{run_id}", headers=bob).json()

        response = client.patch(
            f"/v1/runs/{run_id}", json={"is_public": not is_public}, headers=bob
        )

        assert response.status_code == 403
        assert response.json() == {"detail": "Only admins can change a run's visibility"}
        assert client.get(f"/v1/traces/{run_id}", headers=bob).json() == before

    def test_admin_gets_a_404_for_another_users_run(self, client, ann, bob, ann_is_admin, add_run):
        run_id = add_run(bob)

        response = client.patch(f"/v1/runs/{run_id}", json={"is_public": True}, headers=ann)

        assert response.status_code == 404
        assert response.json() == {"detail": "Run not found"}
        assert listed_ids(client) == set()

    def test_other_users_get_a_404(self, client, ann, bob, add_run):
        # Bob can see the public run, but still can't change it.
        for run_id in (add_run(ann), add_run(ann, is_public=True), str(uuid4())):
            response = client.patch(f"/v1/runs/{run_id}", json={"is_public": False}, headers=bob)

            assert response.status_code == 404
            assert response.json() == {"detail": "Run not found"}
        assert len(listed_ids(client)) == 1

    def test_refuses_an_admins_personal_key(self, client, ann, ann_is_admin, personal_key, add_run):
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


class TestIsOwner:
    def test_true_for_the_owner(self, client, ann, personal_key, add_run):
        run_id = add_run(ann)

        assert is_owner_when_read(client, run_id, ann) is True
        key_headers = {"Authorization": f"Bearer {personal_key(ann)}"}
        assert is_owner_when_read(client, run_id, key_headers) is True

    def test_false_for_everyone_else(self, client, ann, bob, service_headers, add_run):
        run_id = add_run(ann, is_public=True)

        for headers in (bob, service_headers, None):
            assert is_owner_when_read(client, run_id, headers) is False

    def test_false_for_a_run_without_an_owner(self, client, ann, add_run):
        run_id = add_run(is_public=True)

        # An anonymous reader has no user id either, which must not count as a match.
        assert is_owner_when_read(client, run_id) is False
        assert is_owner_when_read(client, run_id, ann) is False

    def test_set_on_each_run_in_the_list(self, client, ann, bob, add_run):
        ann_run = add_run(ann, is_public=True)
        bob_run = add_run(bob, is_public=True)

        listed = client.get("/v1/traces", headers=ann).json()

        assert {run["id"]: run["is_owner"] for run in listed} == {ann_run: True, bob_run: False}

    def test_true_when_the_owner_changes_visibility(self, client, ann, ann_is_admin, add_run):
        run_id = add_run(ann)

        for is_public in (True, False):
            response = client.patch(
                f"/v1/runs/{run_id}", json={"is_public": is_public}, headers=ann
            )

            assert response.status_code == 200
            assert response.json()["is_owner"] is True

    def test_true_when_the_owner_writes_a_trace(self, client, ann):
        created = client.post("/v1/traces", json={"task": "analyze"}, headers=ann)
        path = f"/v1/traces/{created.json()['id']}"
        finished = client.patch(path, json={"status": "completed"}, headers=ann)
        scored = client.put(f"{path}/outcome", json={"task_success": True}, headers=ann)

        for response in (created, finished, scored):
            assert response.is_success
            assert response.json()["is_owner"] is True


class TestCanPublish:
    def test_true_for_an_admin_who_owns_the_run(self, client, ann, ann_is_admin, add_run):
        for is_public in (True, False):
            assert can_publish_when_read(client, add_run(ann, is_public=is_public), ann) is True

    def test_false_for_an_owner_who_is_not_an_admin(self, client, bob, ann_is_admin, add_run):
        assert can_publish_when_read(client, add_run(bob), bob) is False

    def test_false_for_everyone_else(
        self, client, ann, bob, service_headers, ann_is_admin, add_run
    ):
        run_id = add_run(ann, is_public=True)

        for headers in (bob, service_headers, None):
            assert can_publish_when_read(client, run_id, headers) is False

    def test_false_for_an_admin_who_does_not_own_the_run(
        self, client, ann, bob, ann_is_admin, add_run
    ):
        for run_id in (add_run(bob, is_public=True), add_run(is_public=True)):
            assert can_publish_when_read(client, run_id, ann) is False

    def test_set_in_every_response_to_a_write(self, client, ann, ann_is_admin):
        created = client.post("/v1/traces", json={"task": "analyze"}, headers=ann)
        run_id = created.json()["id"]
        path = f"/v1/traces/{run_id}"
        finished = client.patch(path, json={"status": "completed"}, headers=ann)
        scored = client.put(f"{path}/outcome", json={"task_success": True}, headers=ann)
        published = client.patch(f"/v1/runs/{run_id}", json={"is_public": True}, headers=ann)

        for response in (created, finished, scored, published):
            assert response.is_success
            assert response.json()["can_publish"] is True


class TestScope:
    @pytest.fixture
    def runs(self, ann, bob, add_run):
        """One public and one private run for Ann, for Bob and for nobody."""
        return {
            f"{name} {'public' if is_public else 'private'}": add_run(headers, is_public=is_public)
            for name, headers in (("ann", ann), ("bob", bob), ("nobody", None))
            for is_public in (True, False)
        }

    def test_mine_is_the_users_public_and_private_runs(self, client, ann, personal_key, runs):
        expected = {runs["ann public"], runs["ann private"]}

        assert listed_ids(client, ann, "mine") == expected
        key_headers = {"Authorization": f"Bearer {personal_key(ann)}"}
        assert listed_ids(client, key_headers, "mine") == expected

    def test_mine_finds_runs_older_than_the_newest_50(self, client, ann, bob, add_run):
        ann_runs = {add_run(ann), add_run(ann, is_public=True)}
        for _ in range(51):
            add_run(bob, is_public=True)

        # They are past the default limit of 50, so filtering after it would lose them.
        assert not ann_runs & listed_ids(client, ann)
        assert listed_ids(client, ann, "mine") == ann_runs

    def test_public_is_only_public_runs(self, client, ann, runs):
        expected = {runs["ann public"], runs["bob public"], runs["nobody public"]}

        assert listed_ids(client, ann, "public") == expected
        assert listed_ids(client, None, "public") == expected

    def test_all_is_the_default(self, client, ann, bob, runs):
        public = {runs["ann public"], runs["bob public"], runs["nobody public"]}

        for headers, private in (
            (None, set()),
            (ann, {runs["ann private"]}),
            (bob, {runs["bob private"]}),
        ):
            assert listed_ids(client, headers, "all") == public | private
            by_default = client.get("/v1/traces", headers=headers).json()
            assert client.get("/v1/traces?scope=all", headers=headers).json() == by_default

    def test_mine_without_a_user_looks_like_a_missing_key(self, client, service_headers, runs):
        missing_key = client.post("/v1/traces", json={"task": "analyze"})
        assert missing_key.status_code == 401

        for headers in (None, service_headers):
            response = client.get("/v1/traces?scope=mine", headers=headers)

            assert response.status_code == 401
            assert response.text == missing_key.text
            assert response.headers["WWW-Authenticate"] == missing_key.headers["WWW-Authenticate"]

    def test_refuses_an_unknown_scope(self, client, ann):
        for headers in (None, ann):
            response = client.get("/v1/traces?scope=nonsense", headers=headers)

            assert response.status_code == 422


def test_responses_never_contain_the_owners_id(client, ann, bob, ann_is_admin):
    created = client.post("/v1/traces", json={"task": "analyze"}, headers=ann)
    run_id = created.json()["id"]
    path = f"/v1/traces/{run_id}"
    responses = [
        created,
        client.patch(path, json={"status": "completed"}, headers=ann),
        client.put(f"{path}/outcome", json={"task_success": True}, headers=ann),
        client.patch(f"/v1/runs/{run_id}", json={"is_public": True}, headers=ann),
    ]
    for headers in (ann, bob, None):
        responses.append(client.get("/v1/traces", headers=headers))
        responses.append(client.get(path, headers=headers))

    for response in responses:
        assert response.is_success
        assert run_id in response.text
        assert "user_id" not in response.text
        assert ann["X-Perturvia-User-Id"] not in response.text
