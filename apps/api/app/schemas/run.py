from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from perturvia.faults import FaultPolicy
from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    benchmark: str
    faults: FaultPolicy = Field(default_factory=FaultPolicy)
    seed: Annotated[int, Field(ge=0, le=2**53 - 1)] | None = None


class RunCreated(BaseModel):
    id: UUID
    status: Literal["pending"]
    seed: int
    expires_at: datetime
    gateway_url: str  # contains the token; returned only here


class RunConnect(BaseModel):
    token: str
    agent_name: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class RunConnected(BaseModel):
    id: UUID
    status: Literal["running"]
    seed: int
    config: dict[str, Any]
