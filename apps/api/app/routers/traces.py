from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import current_user, optional_user, require_user
from app.database.dependencies import get_db
from app.models.trace import Span, Trace
from app.models.user import User
from app.schemas.trace import (
    SpanBatch,
    SpanBatchResult,
    TraceCreate,
    TraceDetail,
    TraceOutcomeUpdate,
    TraceRead,
    TraceScope,
    TraceUpdate,
)
from app.strict_json import StrictJSONRoute
from app.visibility import in_scope, owned_trace, visible_to, with_ownership

router = APIRouter(prefix="/v1/traces", tags=["traces"], route_class=StrictJSONRoute)


def _constraint_name(exc: IntegrityError) -> str | None:
    """Return the name of the database constraint that caused ``exc``, if known."""
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)


@router.post("", response_model=TraceRead, status_code=201)
def create_trace(
    trace: TraceCreate,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
):
    new_trace = Trace(**trace.model_dump(exclude_none=True), user_id=user.id)
    if new_trace.started_at is None:
        new_trace.started_at = datetime.now(UTC)
    db.add(new_trace)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        constraint = _constraint_name(exc)
        if constraint == "fk_traces_agent_id_agents":
            raise HTTPException(status_code=422, detail="Agent not found") from exc
        if constraint == "traces_pkey":
            raise HTTPException(status_code=409, detail="Trace already exists") from exc
        raise

    db.refresh(new_trace)

    return with_ownership(new_trace, user)


def _check_users_trace(db: Session, trace_id: UUID, user: User) -> None:
    """Raise an error unless the user may add spans to this trace."""
    trace = owned_trace(db, trace_id, user, lock=True)
    if trace.token_hash is not None:
        raise HTTPException(status_code=409, detail="Gateway runs take spans only from the gateway")


def _record_gateway_activity(db: Session, trace_id: UUID) -> None:
    """Note that the gateway sent spans, or raise an error if the run can't take them."""
    # Locked so that a gateway run can't end while its spans are being stored.
    trace = db.get(Trace, trace_id, with_for_update=True)
    if trace is None or trace.token_hash is None:
        raise HTTPException(status_code=404, detail="Trace not found")
    if trace.status != "running":
        raise HTTPException(status_code=409, detail="Run has ended")
    trace.last_activity_at = func.now()


@router.post("/{trace_id}/spans", response_model=SpanBatchResult, status_code=201)
def ingest_spans(
    trace_id: UUID,
    batch: SpanBatch,
    user: Annotated[User | None, Depends(current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    # The gateway's key is a service key that acts for nobody.
    if user is None:
        _record_gateway_activity(db, trace_id)
    else:
        _check_users_trace(db, trace_id, user)

    rows = [{**span.model_dump(), "trace_id": trace_id} for span in batch.spans]
    stmt = (
        insert(Span).values(rows).on_conflict_do_nothing(index_elements=["id"]).returning(Span.id)
    )

    try:
        inserted_ids = db.scalars(stmt).all()
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _constraint_name(exc) == "uq_spans_trace_id_sequence":
            raise HTTPException(status_code=409, detail="Duplicate span sequence") from exc
        raise

    return SpanBatchResult(received=len(batch.spans), inserted=len(inserted_ids))


@router.patch("/{trace_id}", response_model=TraceRead)
def finish_trace(
    trace_id: UUID,
    update: TraceUpdate,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
):
    trace = owned_trace(db, trace_id, user, lock=True)
    if trace.token_hash is not None:
        raise HTTPException(status_code=409, detail="Gateway runs end with submit_report")
    if trace.status != "running":
        raise HTTPException(status_code=409, detail="Trace is already finished")

    trace.status = update.status
    trace.final_output = update.final_output
    trace.ended_at = update.ended_at or datetime.now(UTC)

    db.commit()
    db.refresh(trace)

    return with_ownership(trace, user)


@router.put("/{trace_id}/outcome", response_model=TraceRead)
def set_trace_outcome(
    trace_id: UUID,
    outcome: TraceOutcomeUpdate,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
):
    trace = owned_trace(db, trace_id, user)
    if trace.token_hash is not None:
        # Otherwise an owner could make up a score and publish it.
        raise HTTPException(status_code=409, detail="Gateway runs are scored by Perturvia")

    # Replaces the whole outcome, so re-evaluating a trace never leaves stale keys.
    trace.outcome = outcome.root

    db.commit()
    db.refresh(trace)

    return with_ownership(trace, user)


@router.get("", response_model=list[TraceRead])
def list_traces(
    user: Annotated[User | None, Depends(optional_user)],
    db: Annotated[Session, Depends(get_db)],
    scope: TraceScope = "all",
    agent_id: UUID | None = None,
    experiment_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    if scope == "mine" and user is None:
        # The same answer as for a missing key, because signing in is what's needed.
        raise HTTPException(
            status_code=401,
            detail="Invalid API key",
            headers={"WWW-Authenticate": "Bearer"},
        )

    query = select(Trace).where(in_scope(user, scope))
    if agent_id is not None:
        query = query.where(Trace.agent_id == agent_id)
    if experiment_id is not None:
        query = query.where(Trace.experiment_id == experiment_id)
    query = query.order_by(Trace.created_at.desc(), Trace.id.desc()).limit(limit)
    return [with_ownership(trace, user) for trace in db.scalars(query)]


@router.get("/{trace_id}", response_model=TraceDetail)
def get_trace(
    trace_id: UUID,
    user: Annotated[User | None, Depends(optional_user)],
    db: Annotated[Session, Depends(get_db)],
):
    trace = db.scalar(select(Trace).where(Trace.id == trace_id, visible_to(user)))
    if trace is None:
        # The same answer for a hidden run, so its existence isn't revealed.
        raise HTTPException(status_code=404, detail="Trace not found")
    return with_ownership(trace, user)
