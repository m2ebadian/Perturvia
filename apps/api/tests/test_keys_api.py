from typing import Annotated
from uuid import UUID, uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update

from app.api_keys import create_personal_key, generate_key
from app.auth import require_api_key
from app.database.dependencies import get_db
from app.models.api_key import ApiKey
from app.models.user import User
from app.run_tokens import hash_token


@pytest.fixture
def ann(create_user, service_headers):
    """The headers of a request from the website, acting for Ann."""
    return {**service_headers, "X-Perturvia-User-Id": str(create_user("ann"))}


@pytest.fixture
def bob(create_user, service_headers):
    """The headers of a request from the website, acting for Bob."""
    return {**service_headers, "X-Perturvia-User-Id": str(create_user("bob"))}


@pytest.fixture
def stored_key(db_session_factory):
    """Read a key's row straight from the database."""

    def read(key_id: str) -> ApiKey:
        with db_session_factory() as db:
            return db.get_one(ApiKey, UUID(key_id))

    return read


@pytest.fixture
def use_key(db_session_factory):
    """Send a key to a small app whose only route needs one."""
    app = FastAPI()

    @app.get("/")
    def read_key(api_key: Annotated[ApiKey, Depends(require_api_key)]):
        return {"id": api_key.id}

    def override_get_db():
        with db_session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    return lambda key: client.get("/", headers={"Authorization": f"Bearer {key}"})


def create_key(client, headers, name="laptop"):
    response = client.post("/v1/keys", json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def request_every_endpoint(client, headers):
    return [
        client.post("/v1/keys", json={"name": "laptop"}, headers=headers),
        client.get("/v1/keys", headers=headers),
        client.delete(f"/v1/keys/{uuid4()}", headers=headers),
    ]


class TestCreateKey:
    def test_returns_a_working_key_once(self, client, ann, use_key):
        response = client.post("/v1/keys", json={"name": " laptop "}, headers=ann)

        assert response.status_code == 201
        assert response.headers["Cache-Control"] == "no-store"
        created = response.json()
        assert created["name"] == "laptop"
        assert created["prefix"] == created["key"][:8]
        assert use_key(created["key"]).json() == {"id": created["id"]}

    def test_stores_only_the_hash(self, client, ann, db_session_factory):
        created = create_key(client, ann)

        with db_session_factory() as db:
            row = db.execute(
                text("SELECT * FROM api_keys WHERE id = :id"), {"id": created["id"]}
            ).mappings()
            values = dict(row.one())
        assert values["kind"] == "personal"
        assert str(values["user_id"]) == ann["X-Perturvia-User-Id"]
        assert values["key_hash"] == hash_token(created["key"])
        secret = created["key"].removeprefix("pvk_")
        assert all(secret not in str(value) for value in values.values())

    def test_allows_10_active_keys(self, client, ann, bob):
        keys = [create_key(client, ann) for _ in range(10)]

        refused = client.post("/v1/keys", json={"name": "laptop"}, headers=ann)

        assert refused.status_code == 409
        assert refused.json() == {"detail": "A user can have at most 10 active keys"}
        # The limit is per user.
        create_key(client, bob)
        # Revoking a key makes room for another.
        client.delete(f"/v1/keys/{keys[0]['id']}", headers=ann)
        create_key(client, ann)

    @pytest.mark.parametrize("name", ["", "   ", "a" * 256, "a\0b"])
    def test_rejects_an_invalid_name(self, client, ann, name):
        response = client.post("/v1/keys", json={"name": name}, headers=ann)

        assert response.status_code == 422


class TestListKeys:
    def test_lists_only_the_users_keys_newest_first(self, client, ann, bob):
        first = create_key(client, ann, "first")
        create_key(client, bob, "bobs")
        second = create_key(client, ann, "second")

        response = client.get("/v1/keys", headers=ann)

        assert response.status_code == 200
        assert [key["id"] for key in response.json()] == [second["id"], first["id"]]

    def test_never_returns_the_key_or_its_hash(self, client, ann):
        key = create_key(client, ann)["key"]

        response = client.get("/v1/keys", headers=ann)

        assert set(response.json()[0]) == {
            "id",
            "name",
            "prefix",
            "created_at",
            "last_used_at",
            "revoked_at",
        }
        assert key not in response.text
        assert hash_token(key) not in response.text


class TestRevokeKey:
    def test_revoked_key_stops_working(self, client, ann, stored_key, use_key):
        created = create_key(client, ann)

        response = client.delete(f"/v1/keys/{created['id']}", headers=ann)

        assert response.status_code == 204
        assert stored_key(created["id"]).revoked_at is not None
        assert use_key(created["key"]).status_code == 401

    def test_revoking_again_keeps_the_first_time(self, client, ann, stored_key):
        url = f"/v1/keys/{create_key(client, ann)['id']}"
        client.delete(url, headers=ann)
        revoked_at = stored_key(url.split("/")[-1]).revoked_at

        response = client.delete(url, headers=ann)

        assert response.status_code == 204
        assert stored_key(url.split("/")[-1]).revoked_at == revoked_at

    def test_other_keys_are_not_found(self, client, ann, bob, db_session_factory, stored_key):
        bobs_id = create_key(client, bob)["id"]
        with db_session_factory() as db:
            service_id = str(db.scalars(select(ApiKey.id).where(ApiKey.kind == "service")).one())

        for key_id in (bobs_id, service_id, str(uuid4())):
            response = client.delete(f"/v1/keys/{key_id}", headers=ann)

            assert response.status_code == 404
            assert response.json() == {"detail": "Key not found"}
        assert stored_key(bobs_id).revoked_at is None
        assert stored_key(service_id).revoked_at is None


class TestAccess:
    def test_service_key_must_act_for_a_user(self, client, service_headers):
        for response in request_every_endpoint(client, service_headers):
            assert response.status_code == 403
            assert response.json() == {"detail": "This endpoint needs a user"}

    def test_refuses_a_personal_key(self, client, ann):
        key = create_key(client, ann)["key"]

        for response in request_every_endpoint(client, {"Authorization": f"Bearer {key}"}):
            assert response.status_code == 403
            assert response.json() == {"detail": "This endpoint needs a service key"}


class TestDisabledUser:
    @pytest.fixture
    def disabled(self, create_user, db_session_factory):
        """A disabled user's id and personal key."""
        user_id = create_user("mallory")
        with db_session_factory() as db:
            _, key = create_personal_key(db, db.get_one(User, user_id), "laptop")
            db.execute(update(User).where(User.id == user_id).values(disabled_at=func.now()))
            db.commit()
        return user_id, key

    def test_personal_key_is_refused_like_an_unknown_key(self, disabled, use_key):
        _, key = disabled

        response = use_key(key)
        unknown = use_key(generate_key())

        assert response.status_code == 401
        assert (response.text, response.headers) == (unknown.text, unknown.headers)

    def test_service_key_cannot_act_for_them(self, client, service_headers, disabled):
        user_id, _ = disabled
        headers = {**service_headers, "X-Perturvia-User-Id": str(user_id)}

        for response in request_every_endpoint(client, headers):
            assert response.status_code == 403
            assert response.json() == {"detail": "This account is disabled"}
