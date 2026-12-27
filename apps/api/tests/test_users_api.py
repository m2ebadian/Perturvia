from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select, update

from app.api_keys import create_personal_key
from app.models.user import User

INVITE_ONLY = {"detail": "Perturvia is invite-only for now"}


@pytest.fixture(autouse=True)
def invite_ann(monkeypatch):
    """Invite mode, with only ann on the list."""
    monkeypatch.delenv("PERTURVIA_SIGNUP", raising=False)
    monkeypatch.setenv("PERTURVIA_ALLOWED_USERS", "ann")


@pytest.fixture
def sign_in(client, service_headers):
    def post(display_name="ann", provider_user_id="1", provider="github"):
        body = {
            "provider": provider,
            "provider_user_id": provider_user_id,
            "display_name": display_name,
        }
        return client.post("/v1/users", json=body, headers=service_headers)

    return post


@pytest.fixture
def stored_users(db_session_factory):
    """Read every user straight from the database."""

    def read() -> list[User]:
        with db_session_factory() as db:
            return list(db.scalars(select(User)))

    return read


def test_creates_an_invited_user(sign_in, stored_users):
    response = sign_in("ann")

    assert response.status_code == 201
    (user,) = stored_users()
    assert response.json()["id"] == str(user.id)
    assert response.json()["display_name"] == "ann"


def test_signing_in_again_updates_the_name(sign_in, stored_users):
    first = sign_in("ann")

    # The new name isn't invited, but existing users don't need to be.
    second = sign_in("ann-renamed")

    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["display_name"] == "ann-renamed"
    assert [user.display_name for user in stored_users()] == ["ann-renamed"]


@pytest.mark.parametrize("allowed_users", ["bob", "", None])
def test_refuses_a_user_who_is_not_invited(sign_in, stored_users, monkeypatch, allowed_users):
    if allowed_users is None:
        monkeypatch.delenv("PERTURVIA_ALLOWED_USERS")
    else:
        monkeypatch.setenv("PERTURVIA_ALLOWED_USERS", allowed_users)

    response = sign_in("ann")

    assert response.status_code == 403
    assert response.json() == INVITE_ONLY
    assert stored_users() == []


def test_invite_list_ignores_case_and_spaces(sign_in, monkeypatch):
    monkeypatch.setenv("PERTURVIA_ALLOWED_USERS", "bob ,  Ann ,")

    assert sign_in("aNN").status_code == 201


def test_open_sign_up_allows_anyone(sign_in, monkeypatch):
    monkeypatch.setenv("PERTURVIA_SIGNUP", "open")

    assert sign_in("stranger").status_code == 201


def test_misspelled_sign_up_mode_means_invite_only(sign_in, monkeypatch):
    monkeypatch.setenv("PERTURVIA_SIGNUP", "opne")

    response = sign_in("stranger")

    assert response.status_code == 403
    assert response.json() == INVITE_ONLY


def test_refuses_a_disabled_user(sign_in, db_session_factory):
    sign_in("ann")
    with db_session_factory() as db:
        db.execute(update(User).values(disabled_at=func.now()))
        db.commit()

    response = sign_in("ann")

    assert response.status_code == 403
    assert response.json() == {"detail": "This account is disabled"}


def test_refuses_a_personal_key(client, create_user, db_session_factory):
    user_id = create_user("ann")
    with db_session_factory() as db:
        _, key = create_personal_key(db, db.get(User, user_id), "laptop")

    body = {"provider": "github", "provider_user_id": "1", "display_name": "ann"}
    response = client.post("/v1/users", json=body, headers={"Authorization": f"Bearer {key}"})

    assert response.status_code == 403


def test_refuses_a_request_without_a_key(client):
    body = {"provider": "github", "provider_user_id": "1", "display_name": "ann"}

    assert client.post("/v1/users", json=body).status_code == 401


def test_rejects_another_provider(sign_in):
    assert sign_in(provider="gitlab").status_code == 422


@pytest.mark.parametrize("field", ["display_name", "provider_user_id"])
def test_rejects_null_characters(sign_in, stored_users, field):
    # PostgreSQL can't store them, so without the check this would be a 500.
    response = sign_in(**{field: "a\0b"})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]
    assert stored_users() == []


def test_two_sign_ins_at_once_create_one_user(sign_in, stored_users):
    both_ready = Barrier(2)

    def sign_in_together(_):
        both_ready.wait()
        return sign_in("ann").status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(sign_in_together, range(2)))

    assert sorted(statuses) == [200, 201]
    assert len(stored_users()) == 1
