"""Store WeCom domain ownership proof files per host and application side.

Revision ID: wecom_login_002
Revises: wecom_login_001
"""

import sqlalchemy as sa
from alembic import op

revision = "wecom_login_002"
down_revision = "wecom_login_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "px_wecom_admin_login_domain_proofs",
        sa.Column("host", sa.String(253), primary_key=True),
        sa.Column("side", sa.String(16), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("filename", sa.String(78), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "(side = 'admin' AND tenant_id IS NULL) OR "
            "(side = 'tenant' AND tenant_id IS NOT NULL AND tenant_id > 0)",
            name="ck_px_wecom_admin_login_domain_proof_side",
        ),
        sa.CheckConstraint(
            "octet_length(content) BETWEEN 1 AND 512",
            name="ck_px_wecom_admin_login_domain_proof_size",
        ),
    )


def downgrade() -> None:
    op.drop_table("px_wecom_admin_login_domain_proofs")
