from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import literal_column
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.auth import require_service_key
from app.database.dependencies import get_db
from app.models.user import User
from app.schemas.user import UserRead, UserSignIn
from app.signup import may_sign_up
from app.strict_json import StrictJSONRoute

router = APIRouter(
    prefix="/v1/users",
    tags=["users"],
    route_class=StrictJSONRoute,
    dependencies=[Depends(require_service_key)],
)


@router.post("", response_model=UserRead, status_code=201)
def sign_in(body: UserSignIn, response: Response, db: Annotated[Session, Depends(get_db)]):
    """Create the user, or update their name if they already exist."""
    # One statement, so two sign-ins at once can't both create the user.
    statement = (
        insert(User)
        .values(**body.model_dump())
        .on_conflict_do_update(
            constraint="uq_users_provider_user", set_={"display_name": body.display_name}
        )
        # "old" is the row before the update. A new user had no row, so NULL means
        # created. Needs PostgreSQL 18.
        .returning(User, literal_column("old.id IS NULL"))
    )
    user, created = db.execute(statement).one()

    # Refused before the commit, so nothing is saved.
    if created and not may_sign_up(body.display_name):
        raise HTTPException(status_code=403, detail="Perturvia is invite-only for now")
    if user.disabled_at is not None:
        raise HTTPException(status_code=403, detail="This account is disabled")
    db.commit()

    if not created:
        response.status_code = 200
    return user
