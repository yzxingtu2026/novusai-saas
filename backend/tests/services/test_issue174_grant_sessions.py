"""Grant and employee-session invariants without external infrastructure."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.security import tenant_admin_session_epoch_matches
from app.exceptions import AuthenticationException, BusinessException
from app.services.common.auth_domains.tenant_admin_auth import AuthTenantAdminDomain
from app.services.tenant.grant_authority_service import GrantAuthorityService
from app.services.tenant.tenant_admin_service import TenantAdminService


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("allowed", "node_permissions", "role_permissions", "accepted"),
    [
        ({1, 2}, [1], [2], True),
        ({1}, [1], [2], False),
        ({2}, [1], [2], False),
    ],
)
async def test_position_grant_checks_all_effective_permissions(
    monkeypatch, allowed, node_permissions, role_permissions, accepted
) -> None:
    db = AsyncMock()
    node = SimpleNamespace(
        permissions=[
            SimpleNamespace(id=value, is_enabled=True, is_deleted=False)
            for value in node_permissions
        ]
    )
    role = SimpleNamespace(
        permissions=[
            SimpleNamespace(id=value, is_enabled=True, is_deleted=False)
            for value in role_permissions
        ]
    )
    first = MagicMock()
    first.scalar_one_or_none.return_value = node
    second = MagicMock()
    second.scalar_one_or_none.return_value = role
    db.execute.side_effect = [first, second]
    monkeypatch.setattr(
        GrantAuthorityService, "_actor_permissions", AsyncMock(return_value=allowed)
    )

    grant = GrantAuthorityService(db, tenant_id=3)
    if accepted:
        await grant.require_position(7, org_node_id=4, role_id=9)
    else:
        with pytest.raises(BusinessException):
            await grant.require_position(7, org_node_id=4, role_id=9)


@pytest.mark.asyncio
async def test_disable_bumps_epoch_and_revokes_while_row_is_locked() -> None:
    db = AsyncMock()
    admin = SimpleNamespace(
        id=5, tenant_id=3, is_active=True, session_revocation_epoch=0
    )
    result = MagicMock()
    result.scalar_one_or_none.return_value = admin
    db.execute.return_value = result
    service = TenantAdminService(db, tenant_id=3)
    service.update = AsyncMock(return_value=admin)
    revoke = AsyncMock()

    with patch(
        "app.services.tenant.tenant_admin_service.AuthService",
        return_value=SimpleNamespace(
            token_sessions=SimpleNamespace(force_logout=revoke)
        ),
    ):
        await service.update_admin(5, {"is_active": False})

    assert admin.session_revocation_epoch == 1
    assert db.execute.call_args.args[0]._for_update_arg is not None
    revoke.assert_awaited_once_with(user_type="tenant_admin", user_id=5, tenant_id=3)
    assert (
        tenant_admin_session_epoch_matches({"tenant_admin_session_epoch": 0}, 1)
        is False
    )
    assert (
        tenant_admin_session_epoch_matches({"tenant_admin_session_epoch": 1}, 1) is True
    )


@pytest.mark.asyncio
async def test_login_rechecks_disabled_employee_under_lock() -> None:
    db = AsyncMock()
    disabled = SimpleNamespace(id=5, is_active=False)
    result = MagicMock()
    result.scalar_one_or_none.return_value = disabled
    db.execute.return_value = result
    domain = AuthTenantAdminDomain(SimpleNamespace(db=db))

    with pytest.raises(AuthenticationException):
        await domain.issue_login_tokens(SimpleNamespace(id=5, is_active=True))

    assert db.execute.call_args.args[0]._for_update_arg is not None
