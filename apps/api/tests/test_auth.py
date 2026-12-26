import logging
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.api_keys import create_service_key, generate_key
from app.auth import require_api_key
from app.database.dependencies import get_db
from app.models.api_key import ApiKey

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
    """A client for a small app whose only route needs an API key."""
    # Alembic's logging setup disables loggers that exist when migrations run.
    monkeypatch.setattr(logging.getLogger("app.auth"), "disabled", False)
    app = FastAPI()

    @app.get("/key")
    def read_key(api_key: Annotated[ApiKey, Depends(require_api_key)]):
        return {"id": api_key.id}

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
