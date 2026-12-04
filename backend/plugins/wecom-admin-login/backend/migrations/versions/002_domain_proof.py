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


def upgrade():
    op.create_table(
        "px_wecom_admin_login_domain_proofs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("side", sa.String(16), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("host", sa.String(253), nullable=False),
        sa.Column("filename", sa.String(80), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "(side = 'admin' AND tenant_id IS NULL) OR "
            "(side = 'tenant' AND tenant_id IS NOT NULL)",
            name="ck_px_wecom_admin_login_domain_proof_side",
        ),
        sa.CheckConstraint(
            "octet_length(content) <= 512",
            name="ck_px_wecom_admin_login_domain_proof_size",
        ),
    )
    op.create_index(
        "uq_px_wecom_admin_login_domain_proof_admin_host",
        "px_wecom_admin_login_domain_proofs",
        ["host"],
        unique=True,
        postgresql_where=sa.text("side = 'admin'"),
    )
    op.create_index(
        "uq_px_wecom_admin_login_domain_proof_tenant_host",
        "px_wecom_admin_login_domain_proofs",
        ["tenant_id", "host"],
        unique=True,
        postgresql_where=sa.text("side = 'tenant'"),
    )


def downgrade():
    op.drop_table("px_wecom_admin_login_domain_proofs")
