"""Decides who is an admin."""

import os

from app.models.user import User

ADMIN_IDS_ENV_VAR = "PERTURVIA_ADMIN_GITHUB_IDS"


def _admin_ids() -> set[str]:
    """Return the GitHub numeric ids of the admins."""
    ids = os.getenv(ADMIN_IDS_ENV_VAR, "").split(",")
    return {github_id.strip() for github_id in ids if github_id.strip()}


def is_admin(user: User) -> bool:
    """Whether this user is an admin."""
    # Matched by id, because a GitHub username can be renamed and then taken by someone else.
    return user.provider == "github" and user.provider_user_id in _admin_ids()
