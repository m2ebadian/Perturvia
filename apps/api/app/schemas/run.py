from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from perturvia.faults import FaultPolicy
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.trace import TraceStatus

AgentName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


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


class RunUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_public: bool


class RunConnect(BaseModel):
    token: str
    agent_name: AgentName


class RunConnected(BaseModel):
    id: UUID
    status: Literal["running"]
    seed: int
    config: dict[str, Any]
    expires_at: datetime
    next_sequence: int
    report_schema: dict[str, Any]


class RunStatusCheck(BaseModel):
    token: str


class RunStatus(BaseModel):
    status: TraceStatus


class RunReport(BaseModel):
    token: str
    agent_name: AgentName
    report: dict[str, Any]
    # How many sequence numbers the gateway handed out, to detect lost spans.
    tool_calls: Annotated[int, Field(ge=0)]


class ReportResult(BaseModel):
    accepted: bool
    errors: list[str]
    attempts_left: int
    status: TraceStatus
