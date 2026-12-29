"""Who counts as an admin."""

import pytest

from app.admins import is_admin
from app.models.user import User


def github_user(provider_user_id: str) -> User:
    return User(provider="github", provider_user_id=provider_user_id, display_name="ann")


def test_nobody_is_an_admin_when_unset(monkeypatch):
    monkeypatch.delenv("PERTURVIA_ADMIN_GITHUB_IDS", raising=False)

    assert is_admin(github_user("123")) is False


@pytest.mark.parametrize("admin_ids", ["", "  ", ",", " , "])
def test_nobody_is_an_admin_when_empty(monkeypatch, admin_ids):
    monkeypatch.setenv("PERTURVIA_ADMIN_GITHUB_IDS", admin_ids)

    assert is_admin(github_user("123")) is False
    # An empty entry must not match an empty id.
    assert is_admin(github_user("")) is False


@pytest.mark.parametrize("admin_ids", ["123", "123,456", "456,123", " 123 ", "456 ,  123 ,"])
def test_a_listed_id_is_an_admin(monkeypatch, admin_ids):
    monkeypatch.setenv("PERTURVIA_ADMIN_GITHUB_IDS", admin_ids)

    assert is_admin(github_user("123")) is True


# "12" and "1234" would match if the setting were searched as text.
@pytest.mark.parametrize("github_id", ["789", "12", "1234"])
def test_an_unlisted_id_is_not_an_admin(monkeypatch, github_id):
    monkeypatch.setenv("PERTURVIA_ADMIN_GITHUB_IDS", "123,456")

    assert is_admin(github_user(github_id)) is False


def test_a_username_is_not_an_id(monkeypatch):
    monkeypatch.setenv("PERTURVIA_ADMIN_GITHUB_IDS", "ann")

    assert is_admin(github_user("123")) is False


def test_another_provider_is_never_an_admin(monkeypatch):
    monkeypatch.setenv("PERTURVIA_ADMIN_GITHUB_IDS", "123")
    user = User(provider="gitlab", provider_user_id="123", display_name="ann")

    assert is_admin(user) is False
