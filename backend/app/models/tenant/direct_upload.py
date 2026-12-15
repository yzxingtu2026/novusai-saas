"""Ephemeral provider leases. Separate from business attachments and recycle bins."""

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import Base


class DirectUpload(Base):
    __tablename__ = "attachment_direct_uploads"
    __table_args__ = (
        Index("ix_direct_upload_sweep", "sweep_at"),
        Index("ix_direct_upload_owner", "tenant_id", "actor", "expires_at"),
    )

    upload_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[int]
    actor: Mapped[str] = mapped_column(String(160))
    purpose: Mapped[str] = mapped_column(String(80))
    config_hash: Mapped[str] = mapped_column(String(64))
    path: Mapped[str] = mapped_column(String(512), unique=True)
    size: Mapped[int] = mapped_column(BigInteger)
    mime_type: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict] = mapped_column(JSON)
    attachment_id: Mapped[int | None]
    aborted: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    sweep_at: Mapped[datetime] = mapped_column(DateTime)
