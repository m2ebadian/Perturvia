from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


class Trace(Base):
    __tablename__ = "traces"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'no_report', 'expired')",
            name="ck_traces_status",
        ),
        CheckConstraint(
            "end_reason IN ('report', 'invalid_report', 'inactive', 'token_expired')",
            name="ck_traces_end_reason",
        ),
        UniqueConstraint("token_hash", name="uq_traces_token_hash"),
        Index("ix_traces_status_last_activity_at", "status", "last_activity_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    agent_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL", name="fk_traces_agent_id_agents"),
        nullable=True,
        index=True,
    )
    # Deleting a user keeps their runs, without an owner.
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_traces_user_id_users"),
        nullable=True,
        index=True,
    )
    is_public: Mapped[bool] = mapped_column(server_default=text("false"))
    task: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), server_default=text("'running'"))
    config: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    seed: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    experiment_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    trial_number: Mapped[int | None] = mapped_column(nullable=True)
    final_output: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # When the first agent connected. NULL until then for gateway runs.
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # SHA-256 hex of the run token. NULL for SDK traces.
    token_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The accepted report.
    report: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # How many invalid reports were received.
    report_attempts: Mapped[int] = mapped_column(server_default=text("0"))
    # Why a gateway run ended. NULL for SDK traces.
    end_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The last connect or span batch. NULL for SDK traces.
    last_activity_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Connects to a run that was already running.
    gateway_restarts: Mapped[int] = mapped_column(server_default=text("0"))
    spans: Mapped[list["Span"]] = relationship(order_by="Span.sequence")


class Span(Base):
    __tablename__ = "spans"
    __table_args__ = (
        CheckConstraint("kind IN ('agent', 'llm', 'tool')", name="ck_spans_kind"),
        CheckConstraint("status IN ('ok', 'error')", name="ck_spans_status"),
        CheckConstraint("status = 'error' OR error_type IS NULL", name="ck_spans_error_type"),
        UniqueConstraint("trace_id", "sequence", name="uq_spans_trace_id_sequence"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    trace_id: Mapped[UUID] = mapped_column(
        ForeignKey("traces.id", ondelete="CASCADE", name="fk_spans_trace_id_traces")
    )
    parent_span_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    sequence: Mapped[int] = mapped_column()
    kind: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(255))
    agent_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(20))
    error_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[float] = mapped_column()
    attributes: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    fault: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    retry_of_span_id: Mapped[UUID | None] = mapped_column(nullable=True)
    input_span_ids: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid), server_default=text("'{}'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
