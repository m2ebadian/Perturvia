"""Checks the API key of a request."""

import logging
from typing import Annotated, NoReturn

from fastapi import Depends, Header, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api_keys import KEY_PREFIX, display_prefix
from app.database.dependencies import get_db
from app.models.api_key import ApiKey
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

    api_key.last_used_at = func.now()
    db.commit()
    return api_key
