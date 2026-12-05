"""Track tenant administrator session generations.

Revision ID: issue174_admin_session_epoch
Revises: platform_builtin_rollout_v1
"""

import sqlalchemy as sa
from alembic import op

revision = "issue174_admin_session_epoch"
down_revision = "platform_builtin_rollout_v1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tenant_admins",
        sa.Column(
            "session_revocation_epoch",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )


def downgrade() -> None:
    op.drop_column("tenant_admins", "session_revocation_epoch")
