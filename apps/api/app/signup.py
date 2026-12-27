"""Decides who may create an account."""

import os

SIGNUP_ENV_VAR = "PERTURVIA_SIGNUP"
ALLOWED_USERS_ENV_VAR = "PERTURVIA_ALLOWED_USERS"


def _allowed_users() -> set[str]:
    """Return the invited usernames in lowercase."""
    names = os.getenv(ALLOWED_USERS_ENV_VAR, "").split(",")
    return {name.strip().lower() for name in names if name.strip()}


def may_sign_up(username: str) -> bool:
    """Whether a new user with this username may create an account."""
    # Anything but "open" means invite-only, so a typo can't open sign-up.
    if os.getenv(SIGNUP_ENV_VAR) == "open":
        return True
    return username.lower() in _allowed_users()
