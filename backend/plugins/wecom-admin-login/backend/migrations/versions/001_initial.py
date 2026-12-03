"""Create isolated WeCom configuration and explicit administrator bindings.

Revision ID: wecom_login_001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "wecom_login_001"
down_revision = None
branch_labels = ("plugin_wecom_admin_login",)


def upgrade():
    op.create_table(
        "px_wecom_admin_login_configs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("side", sa.String(16), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("corp_id", sa.String(128), nullable=False),
        sa.Column("agent_id", sa.String(64), nullable=False),
        sa.Column("secret_ciphertext", sa.Text(), nullable=False),
        sa.Column("callback_host", sa.String(253), nullable=False),
        sa.Column(
            "enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.CheckConstraint(
            "(side = 'admin' AND tenant_id IS NULL) OR (side = 'tenant' AND tenant_id IS NOT NULL)",
            name="ck_px_wecom_admin_login_config_side",
        ),
    )
    op.create_index(
        "uq_px_wecom_admin_login_config_admin",
        "px_wecom_admin_login_configs",
        ["side"],
        unique=True,
        postgresql_where=sa.text("tenant_id IS NULL"),
    )
    op.create_index(
        "uq_px_wecom_admin_login_config_tenant",
        "px_wecom_admin_login_configs",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("tenant_id IS NOT NULL"),
    )
    op.create_table(
        "px_wecom_admin_login_bindings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("side", sa.String(16), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("corp_id", sa.String(128), nullable=False),
        sa.Column("userid", sa.String(128), nullable=False),
        sa.Column("config_revision", sa.String(64), nullable=False),
        sa.Column("admin_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "(side = 'admin' AND tenant_id IS NULL) OR (side = 'tenant' AND tenant_id IS NOT NULL)",
            name="ck_px_wecom_admin_login_binding_side",
        ),
    )
    op.create_index(
        "uq_px_wecom_admin_login_member_admin",
        "px_wecom_admin_login_bindings",
        ["corp_id", "userid"],
        unique=True,
        postgresql_where=sa.text("side = 'admin'"),
    )
    op.create_index(
        "uq_px_wecom_admin_login_member_tenant",
        "px_wecom_admin_login_bindings",
        ["tenant_id", "corp_id", "userid"],
        unique=True,
        postgresql_where=sa.text("side = 'tenant'"),
    )
    op.create_index(
        "uq_px_wecom_admin_login_admin_admin",
        "px_wecom_admin_login_bindings",
        ["admin_id"],
        unique=True,
        postgresql_where=sa.text("side = 'admin'"),
    )
    op.create_index(
        "uq_px_wecom_admin_login_admin_tenant",
        "px_wecom_admin_login_bindings",
        ["tenant_id", "admin_id"],
        unique=True,
        postgresql_where=sa.text("side = 'tenant'"),
    )


def downgrade():
    op.drop_table("px_wecom_admin_login_bindings")
    op.drop_table("px_wecom_admin_login_configs")
