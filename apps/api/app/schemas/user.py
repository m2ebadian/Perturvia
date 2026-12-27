from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.schemas.text import ShortText


class UserSignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["github"]
    provider_user_id: ShortText
    display_name: ShortText


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    display_name: str
    created_at: datetime
