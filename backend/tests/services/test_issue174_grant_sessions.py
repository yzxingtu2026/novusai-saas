"""Employee-session invariants without external infrastructure."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from fastapi import HTTPException, Request

from app.core.security import (
    TENANT_ADMIN_SESSION_EPOCH_CLAIM,
    TENANT_SESSION_EPOCH_CLAIM,
    tenant_admin_session_epoch_matches,
)
from app.exceptions import AuthenticationException
from app.login_provider import flows
from app.services.common.auth_domains.tenant_admin_auth import AuthTenantAdminDomain
from app.services.tenant.tenant_admin_service import TenantAdminService

pytestmark = [pytest.mark.asyncio, pytest.mark.behavioral]


@pytest.mark.parametrize(
    ("was_active", "active", "final_epoch"),
    [(True, False, 1), (False, False, 0), (False, True, 0)],
)
async def test_status_changes_lock_employee_and_queue_only_real_disables(
    was_active, active, final_epoch
) -> None:
    db = AsyncMock()
    admin = SimpleNamespace(
        id=5, tenant_id=3, is_active=was_active, session_revocation_epoch=0
    )
    result = MagicMock()
    result.scalar_one_or_none.return_value = admin
    db.execute.return_value = result
    service = TenantAdminService(db, tenant_id=3)
    service.update = AsyncMock(return_value=admin)
    with patch(
        "app.sio.tenant_revocation.schedule_tenant_admin_revocation", new_callable=Mock
    ) as schedule:
        await service.update_admin(5, {"is_active": active})

    assert admin.session_revocation_epoch == final_epoch
    assert db.execute.call_args.args[0]._for_update_arg is not None
    if final_epoch:
        schedule.assert_called_once_with(db, 3, 5, 1)
    else:
        schedule.assert_not_called()
    assert tenant_admin_session_epoch_matches({}, final_epoch) is (final_epoch == 0)
    assert tenant_admin_session_epoch_matches(
        {TENANT_ADMIN_SESSION_EPOCH_CLAIM: final_epoch}, final_epoch
    )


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


@pytest.mark.parametrize(
    "password_confirmation", [("original-hash", 1), ("different-hash", 2)]
)
async def test_password_confirmation_requires_the_locked_hash_and_epoch(
    password_confirmation,
) -> None:
    db = AsyncMock()
    active = SimpleNamespace(
        id=5,
        is_active=True,
        password_hash="original-hash",
        session_revocation_epoch=2,
        login_fail_count=3,
    )
    result = MagicMock()
    result.scalar_one_or_none.return_value = active
    db.execute.return_value = result
    domain = AuthTenantAdminDomain(SimpleNamespace(db=db))

    with pytest.raises(AuthenticationException):
        await domain.issue_login_tokens(
            active, password_confirmation=password_confirmation
        )

    assert active.login_fail_count == 3
    assert db.execute.await_count == 1


@pytest.mark.parametrize(
    ("claim_epoch", "employee_epoch", "accepted"),
    [(None, 0, True), (None, 1, False), (1, 1, True)],
)
async def test_wecom_binding_checks_current_employee_generation(
    monkeypatch, claim_epoch, employee_epoch, accepted
) -> None:
    claims = {"jti": "fixture-binding-session", TENANT_SESSION_EPOCH_CLAIM: 0}
    if claim_epoch is not None:
        claims[TENANT_ADMIN_SESSION_EPOCH_CLAIM] = claim_epoch
    monkeypatch.setattr(flows, "regular_admin_claims", AsyncMock(return_value=claims))
    account = AsyncMock(
        return_value=SimpleNamespace(session_revocation_epoch=employee_epoch)
    )
    monkeypatch.setattr(flows, "_admin_account", account)
    request = Request({"type": "http", "headers": []})
    db = SimpleNamespace(scalar=AsyncMock(return_value=0))
    if accepted:
        assert await flows._binding_session(
            db, request, "tenant", 3, 5, locked=True
        ) == (flows._digest("fixture-binding-session"))
    else:
        with pytest.raises(HTTPException) as denied:
            await flows._binding_session(db, request, "tenant", 3, 5, locked=True)
        assert denied.value.status_code == 401
    account.assert_awaited_once_with(db, "tenant", 3, 5, locked=True)
