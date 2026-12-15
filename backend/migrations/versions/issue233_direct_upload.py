"""Durable, short-lived direct upload leases. No changes to existing attachments."""

import sqlalchemy as sa
from alembic import op

revision = "issue233_direct_upload"
down_revision = "issue174_admin_session_epoch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attachment_direct_uploads",
        sa.Column("upload_id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(160), nullable=False),
        sa.Column("purpose", sa.String(80), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("path", sa.String(512), nullable=False, unique=True),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("mime_type", sa.String(128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("attachment_id", sa.Integer()),
        sa.Column("aborted", sa.Boolean(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("sweep_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_direct_upload_sweep", "attachment_direct_uploads", ["sweep_at"])
    op.create_index(
        "ix_direct_upload_owner",
        "attachment_direct_uploads",
        ["tenant_id", "actor", "expires_at"],
    )


def downgrade() -> None:
    op.drop_table("attachment_direct_uploads")
