import logging
from typing import Annotated
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.api_keys import create_service_key, display_prefix, generate_key
from app.auth import current_user, require_api_key, require_service_key
from app.database.dependencies import get_db
from app.models.api_key import ApiKey
from app.models.user import User
from app.run_tokens import hash_token

# Each refused request, and the reason that is logged for it.
REFUSALS = {
    "missing": "no Authorization header",
    "wrong scheme": "malformed Authorization header",
    "not a perturvia key": "malformed Authorization header",
    "unknown": "unknown key",
    "revoked": "revoked key",
}


@pytest.fixture
def client(db_session_factory, monkeypatch):
    """A client for a small app with one route per dependency."""
    # Alembic's logging setup disables loggers that exist when migrations run.
    monkeypatch.setattr(logging.getLogger("app.auth"), "disabled", False)
    app = FastAPI()

    @app.get("/key")
    def read_key(api_key: Annotated[ApiKey, Depends(require_api_key)]):
        return {"id": api_key.id}

    @app.get("/service")
    def read_service_key(api_key: Annotated[ApiKey, Depends(require_service_key)]):
        return {"id": api_key.id}

    @app.get("/user")
    def read_user(user: Annotated[User | None, Depends(current_user)]):
        return {"user_id": None if user is None else user.id}

    def override_get_db():
        with db_session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app)


@pytest.fixture
def credentials(db_session_factory):
    """The Authorization header of each refused request. None means no header."""
    with db_session_factory() as db:
        revoked = create_service_key(db, "revoked")
        db.execute(update(ApiKey).values(revoked_at=func.now()))
        db.commit()
    return {
        "missing": None,
        "wrong scheme": "Basic abc",
        "not a perturvia key": "Bearer abc123",
        "unknown": f"Bearer {generate_key()}",
        "revoked": f"Bearer {revoked}",
    }


def get_key(client, authorization):
    headers = {} if authorization is None else {"Authorization": authorization}
    return client.get("/key", headers=headers)


@pytest.mark.parametrize("case", REFUSALS)
def test_refuses(client, credentials, case):
    response = get_key(client, credentials[case])

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_every_refusal_is_the_same(client, credentials):
    responses = [get_key(client, credentials[case]) for case in REFUSALS]

    answers = {(r.status_code, r.text, r.headers["WWW-Authenticate"]) for r in responses}
    assert len(answers) == 1


@pytest.mark.parametrize(("case", "reason"), REFUSALS.items())
def test_logs_the_reason_without_the_key(client, credentials, caplog, case, reason):
    authorization = credentials[case]

    get_key(client, authorization)

    assert reason in caplog.text
    if authorization is not None:
        secret = authorization.split()[1]
        assert secret not in caplog.text


def test_accepts_a_valid_key(client, db_session_factory):
    with db_session_factory() as db:
        # A second key, so returning just any key fails.
        create_service_key(db, "other")
        key = create_service_key(db, "web")

    response = get_key(client, f"Bearer {key}")

    with db_session_factory() as db:
        rows = {row.name: row for row in db.scalars(select(ApiKey))}
    assert response.status_code == 200
    assert response.json() == {"id": str(rows["web"].id)}
    assert rows["web"].last_used_at is not None
    assert rows["other"].last_used_at is None


def create_personal_key(db, username):
    """Save a user with a personal key, and return the user's id and the key."""
    user = User(provider="github", provider_user_id=username, display_name=username)
    db.add(user)
    db.flush()
    key = generate_key()
    db.add(
        ApiKey(
            kind="personal",
            user_id=user.id,
            name="laptop",
            prefix=display_prefix(key),
            key_hash=hash_token(key),
        )
    )
    db.commit()
    return str(user.id), key


@pytest.fixture
def ann(db_session_factory):
    """Ann's user id and personal key."""
    with db_session_factory() as db:
        return create_personal_key(db, "ann")


@pytest.fixture
def bob(db_session_factory):
    """Bob's user id and personal key."""
    with db_session_factory() as db:
        return create_personal_key(db, "bob")


@pytest.fixture
def service_key(db_session_factory):
    with db_session_factory() as db:
        return create_service_key(db, "web")


def get_user(client, key, user_id=None):
    headers = {"Authorization": f"Bearer {key}"}
    if user_id is not None:
        headers["X-Perturvia-User-Id"] = user_id
    return client.get("/user", headers=headers)


class TestRequireServiceKey:
    def test_refuses_a_personal_key(self, client, ann):
        _, key = ann

        response = client.get("/service", headers={"Authorization": f"Bearer {key}"})

        assert response.status_code == 403

    def test_accepts_a_service_key(self, client, service_key):
        response = client.get("/service", headers={"Authorization": f"Bearer {service_key}"})

        assert response.status_code == 200


class TestCurrentUser:
    def test_personal_key_acts_for_its_owner(self, client, ann, bob):
        ann_id, key = ann

        response = get_user(client, key)

        assert response.status_code == 200
        assert response.json() == {"user_id": ann_id}

    def test_personal_key_cannot_act_for_another_user(self, client, ann, bob):
        _, key = ann
        bob_id, _ = bob

        assert get_user(client, key, bob_id).status_code == 403

    def test_personal_key_cannot_name_its_own_user(self, client, ann):
        ann_id, key = ann

        assert get_user(client, key, ann_id).status_code == 403

    def test_service_key_acts_for_the_named_user(self, client, service_key, ann, bob):
        bob_id, _ = bob

        response = get_user(client, service_key, bob_id)

        assert response.status_code == 200
        assert response.json() == {"user_id": bob_id}

    def test_service_key_with_an_unknown_user_is_refused(self, client, service_key, ann):
        assert get_user(client, service_key, str(uuid4())).status_code == 403

    def test_service_key_without_a_user_acts_for_nobody(self, client, service_key, ann):
        response = get_user(client, service_key)

        assert response.status_code == 200
        assert response.json() == {"user_id": None}

    def test_user_id_must_be_a_uuid(self, client, service_key):
        response = get_user(client, service_key, "ann")

        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["header", "x-perturvia-user-id"]
