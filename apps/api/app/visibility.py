"""Decides which runs a user may see and change."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import ColumnElement, and_, or_
from sqlalchemy.orm import Session

from app.admins import is_admin
from app.models.trace import Trace
from app.models.user import User
from app.schemas.trace import TraceScope


def visible_to(user: User | None) -> ColumnElement[bool]:
    """Return the query condition for the runs this user may see."""
    is_public = Trace.is_public.is_(True)
    if user is None:
        return is_public
    # A run without an owner matches no user, so it is only seen if it's public.
    return or_(is_public, Trace.user_id == user.id)


def in_scope(user: User | None, scope: TraceScope) -> ColumnElement[bool]:
    """Return the query condition for the runs this user may see in this scope."""
    visible = visible_to(user)
    if scope == "mine":
        if user is None:
            # Comparing with None would match every run without an owner.
            raise ValueError("The scope 'mine' needs a user")
        return and_(visible, Trace.user_id == user.id)
    if scope == "public":
        return and_(visible, Trace.is_public.is_(True))
    return visible


def is_owned_by(trace: Trace, user: User | None) -> bool:
    """Return True if the trace is owned by the user."""
    return user is not None and trace.user_id == user.id


def with_ownership(trace: Trace, user: User | None) -> Trace:
    """Set is_owner and can_publish for this user, so the trace can be returned as a TraceRead."""
    # Plain attributes, not columns: they depend on who asks and are never stored.
    trace.is_owner = is_owned_by(trace, user)
    trace.can_publish = trace.is_owner and is_admin(user)
    return trace


def owned_trace(db: Session, trace_id: UUID, user: User, lock: bool = False) -> Trace:
    """Return the user's trace, or raise a 404 if it doesn't exist or isn't theirs."""
    trace = db.get(Trace, trace_id, with_for_update=lock)
    if trace is None or trace.user_id != user.id:
        # The same answer for both, so a stranger can't learn that a trace exists.
        raise HTTPException(status_code=404, detail="Trace not found")
    return trace
