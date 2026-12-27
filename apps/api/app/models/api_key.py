from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = (
        CheckConstraint("kind IN ('personal', 'service')", name="ck_api_keys_kind"),
        # A personal key belongs to a user. A service key never does.
        CheckConstraint(
            "(kind = 'service' AND user_id IS NULL) OR (kind = 'personal' AND user_id IS NOT NULL)",
            name="ck_api_keys_kind_user_id",
        ),
        UniqueConstraint("key_hash", name="uq_api_keys_key_hash"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    # Deleting a user deletes their keys. NULL for service keys.
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_api_keys_user_id_users"),
        nullable=True,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(20))
    # A label the user picks, for example "laptop".
    name: Mapped[str] = mapped_column(String(255))
    # The first characters of the key, to recognize it by.
    prefix: Mapped[str] = mapped_column(String(20))
    # SHA-256 hex of the key. The key itself is never stored.
    key_hash: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
