"""Checks the API key of a request."""

import logging
from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import Depends, Header, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api_keys import KEY_PREFIX, display_prefix
from app.database.dependencies import get_db
from app.models.api_key import ApiKey
from app.models.user import User
from app.run_tokens import hash_token

logger = logging.getLogger(__name__)

SCHEME = "Bearer "


def _refuse(reason: str) -> NoReturn:
    """Log why a request is refused and raise a 401."""
    logger.warning("Refused request: %s", reason)
    raise HTTPException(
        status_code=401,
        detail="Invalid API key",
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_api_key(
    db: Annotated[Session, Depends(get_db)],
    authorization: Annotated[str | None, Header()] = None,
) -> ApiKey:
    """Return the request's API key, or raise a 401 if it can't be used."""
    if authorization is None:
        _refuse("no Authorization header")
    if not authorization.startswith(SCHEME + KEY_PREFIX):
        _refuse("malformed Authorization header")

    key = authorization.removeprefix(SCHEME)
    api_key = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_token(key)))
    if api_key is None:
        _refuse(f"unknown key {display_prefix(key)}")
    if api_key.revoked_at is not None:
        _refuse(f"revoked key {api_key.prefix}")
    if api_key.user_id is not None:
        owner = db.get(User, api_key.user_id)
        if owner.disabled_at is not None:
            _refuse(f"disabled user, key {api_key.prefix}")

    api_key.last_used_at = func.now()
    db.commit()
    return api_key


def require_service_key(
    api_key: Annotated[ApiKey, Depends(require_api_key)],
) -> ApiKey:
    """Return the request's API key, or raise a 403 if it isn't a service key."""
    if api_key.kind != "service":
        raise HTTPException(status_code=403, detail="This endpoint needs a service key")
    return api_key


def current_user(
    api_key: Annotated[ApiKey, Depends(require_api_key)],
    db: Annotated[Session, Depends(get_db)],
    x_perturvia_user_id: Annotated[UUID | None, Header()] = None,
) -> User | None:
    """Return the user the request is for, or None if a service acts for nobody.

    Only a service key may name a user. A personal key always acts for its owner.
    """
    if api_key.kind != "service":
        if x_perturvia_user_id is not None:
            raise HTTPException(status_code=403, detail="A personal key can't act for another user")
        return db.get(User, api_key.user_id)

    if x_perturvia_user_id is None:
        return None
    user = db.get(User, x_perturvia_user_id)
    if user is None:
        raise HTTPException(status_code=403, detail="Unknown user")
    if user.disabled_at is not None:
        raise HTTPException(status_code=403, detail="This account is disabled")
    return user


def require_user(user: Annotated[User | None, Depends(current_user)]) -> User:
    """Return the user the request is for, or raise a 403 if there isn't one."""
    if user is None:
        raise HTTPException(status_code=403, detail="This endpoint needs a user")
    return user


def optional_user(
    db: Annotated[Session, Depends(get_db)],
    authorization: Annotated[str | None, Header()] = None,
    x_perturvia_user_id: Annotated[UUID | None, Header()] = None,
) -> User | None:
    """Return the user the request is for, or None if it is anonymous.

    A key that can't be used is still a 401. Treating it as anonymous would hide
    the caller's own runs without saying why.
    """
    if authorization is None and x_perturvia_user_id is None:
        return None
    api_key = require_api_key(db, authorization)
    return current_user(api_key, db, x_perturvia_user_id)
