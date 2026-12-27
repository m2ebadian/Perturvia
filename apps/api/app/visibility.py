"""Decides which runs a user may see."""

from sqlalchemy import ColumnElement, or_

from app.models.trace import Trace
from app.models.user import User


def visible_to(user: User | None) -> ColumnElement[bool]:
    """Return the query condition for the runs this user may see."""
    is_public = Trace.is_public.is_(True)
    if user is None:
        return is_public
    # A run without an owner matches no user, so it is only seen if it's public.
    return or_(is_public, Trace.user_id == user.id)
