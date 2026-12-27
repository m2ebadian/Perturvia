from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api_keys import create_personal_key
from app.auth import require_service_key, require_user
from app.database.dependencies import get_db
from app.models.api_key import ApiKey
from app.models.user import User
from app.schemas.api_key import ApiKeyCreate, ApiKeyCreated, ApiKeyRead
from app.strict_json import StrictJSONRoute

router = APIRouter(
    prefix="/v1/keys",
    tags=["keys"],
    route_class=StrictJSONRoute,
    dependencies=[Depends(require_service_key)],
)

MAX_ACTIVE_KEYS = 10


def _check_key_limit(db: Session, user: User) -> None:
    """Raise a 409 if the user can't have another active key."""
    # Locked until the new key is committed, so requests sent at once can't
    # all count the same keys and go over the limit.
    db.execute(select(User.id).where(User.id == user.id).with_for_update())
    active_keys = db.scalar(
        select(func.count())
        .select_from(ApiKey)
        .where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None))
    )
    if active_keys >= MAX_ACTIVE_KEYS:
        raise HTTPException(
            status_code=409, detail=f"A user can have at most {MAX_ACTIVE_KEYS} active keys"
        )


@router.post("", response_model=ApiKeyCreated, status_code=201)
def create_key(
    body: ApiKeyCreate,
    response: Response,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
):
    _check_key_limit(db, user)
    api_key, key = create_personal_key(db, user, body.name)

    # The key must not stay behind in a cache.
    response.headers["Cache-Control"] = "no-store"
    return ApiKeyCreated(**ApiKeyRead.model_validate(api_key).model_dump(), key=key)


@router.get("", response_model=list[ApiKeyRead])
def list_keys(
    user: Annotated[User, Depends(require_user)], db: Annotated[Session, Depends(get_db)]
):
    query = (
        select(ApiKey)
        .where(ApiKey.user_id == user.id)
        .order_by(ApiKey.created_at.desc(), ApiKey.id.desc())
    )
    return db.scalars(query).all()


@router.delete("/{key_id}", status_code=204)
def revoke_key(
    key_id: UUID,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    # Service keys have no user, so they never match.
    revoked_id = db.scalar(
        update(ApiKey)
        .where(ApiKey.id == key_id, ApiKey.user_id == user.id)
        # A key that is already revoked keeps its first time.
        .values(revoked_at=func.coalesce(ApiKey.revoked_at, func.now()))
        .returning(ApiKey.id)
    )
    if revoked_id is None:
        raise HTTPException(status_code=404, detail="Key not found")
    db.commit()
