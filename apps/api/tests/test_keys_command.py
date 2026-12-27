import sys

import pytest
from sqlalchemy import select, update

from app import keys
from app.api_keys import create_personal_key, create_service_key
from app.models.api_key import ApiKey
from app.models.user import User


@pytest.fixture
def run_command(db_session_factory, monkeypatch):
    """Run ``python -m app.keys`` with these arguments on the test database."""
    monkeypatch.setattr(keys, "get_session_factory", lambda: db_session_factory)

    def run(*arguments: str) -> None:
        monkeypatch.setattr(sys, "argv", ["app.keys", *arguments])
        keys.main()

    return run


@pytest.fixture
def service_keys(db_session_factory):
    """Two service keys, by name."""
    with db_session_factory() as db:
        return {name: create_service_key(db, name) for name in ("web", "gateway")}


@pytest.fixture
def revoked_names(db_session_factory):
    """Read the names of the revoked keys."""

    def read() -> list[str]:
        with db_session_factory() as db:
            return list(db.scalars(select(ApiKey.name).where(ApiKey.revoked_at.is_not(None))))

    return read


@pytest.fixture
def disabled_names(db_session_factory):
    """Read the names of the disabled users."""

    def read() -> list[str]:
        with db_session_factory() as db:
            return list(db.scalars(select(User.display_name).where(User.disabled_at.is_not(None))))

    return read


class TestRevoke:
    def test_revokes_the_matching_key(self, run_command, service_keys, revoked_names):
        run_command("revoke", "--prefix", service_keys["web"][:8])

        assert revoked_names() == ["web"]

    def test_refuses_an_ambiguous_prefix(
        self, run_command, service_keys, revoked_names, db_session_factory
    ):
        with db_session_factory() as db:
            db.execute(update(ApiKey).values(prefix="pvk_same"))
            db.commit()

        with pytest.raises(SystemExit) as error:
            run_command("revoke", "--prefix", "pvk_same")

        assert "web, created" in error.value.code
        assert "gateway, created" in error.value.code
        assert revoked_names() == []

    def test_unknown_prefix_is_an_error(self, run_command, service_keys, revoked_names):
        # A whole key pasted by mistake must not be printed back.
        key = service_keys["web"]

        with pytest.raises(SystemExit) as error:
            run_command("revoke", "--prefix", key)

        assert "No active service key" in error.value.code
        assert key not in error.value.code
        assert revoked_names() == []

    def test_ignores_personal_keys(
        self, run_command, create_user, db_session_factory, revoked_names
    ):
        user_id = create_user("ann")
        with db_session_factory() as db:
            _, key = create_personal_key(db, db.get_one(User, user_id), "laptop")

        with pytest.raises(SystemExit):
            run_command("revoke", "--prefix", key[:8])

        assert revoked_names() == []


class TestDisableUser:
    def test_disables_the_user_in_any_case(self, run_command, create_user, disabled_names):
        create_user("Ann")
        create_user("bob")

        run_command("disable-user", "--name", "aNN")

        assert disabled_names() == ["Ann"]

    def test_unknown_name_is_an_error(self, run_command, create_user, disabled_names):
        create_user("ann")

        with pytest.raises(SystemExit) as error:
            run_command("disable-user", "--name", "bob")

        assert error.value.code == "No such user."
        assert disabled_names() == []

    def test_refuses_a_name_that_two_users_have(self, run_command, create_user, disabled_names):
        create_user("ann", provider_user_id="1")
        create_user("Ann", provider_user_id="2")

        with pytest.raises(SystemExit) as error:
            run_command("disable-user", "--name", "ann")

        assert "--github-id" in error.value.code
        assert disabled_names() == []

    def test_disables_the_user_with_the_github_id(self, run_command, create_user, disabled_names):
        # The same name in another case, so only the id tells them apart.
        create_user("ann", provider_user_id="1")
        create_user("Ann", provider_user_id="2")

        run_command("disable-user", "--github-id", "2")

        assert disabled_names() == ["Ann"]

    @pytest.mark.parametrize("arguments", [[], ["--name", "ann", "--github-id", "1"]])
    def test_needs_exactly_one_way_to_find_the_user(
        self, run_command, create_user, disabled_names, arguments
    ):
        create_user("ann", provider_user_id="1")

        with pytest.raises(SystemExit):
            run_command("disable-user", *arguments)

        assert disabled_names() == []
