"""Active account filters for tenant identity selectors."""

from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.models.tenant.tenant_admin import TenantAdmin
from app.models.tenant.tenant_user import TenantUser
from app.repositories.tenant.tenant_admin_repository import TenantAdminRepository
from app.repositories.tenant.tenant_user_repository import TenantUserRepository
from tests.services.conftest import make_scalar_result, make_scalars_result


@pytest.mark.parametrize(
    ("repository_type", "model"),
    [
        (TenantAdminRepository, TenantAdmin),
        (TenantUserRepository, TenantUser),
    ],
)
@pytest.mark.asyncio
async def test_tenant_identity_select_filters_active_accounts_in_count_and_page(
    mock_db,
    repository_type,
    model,
):
    active_account = SimpleNamespace(id=17, is_active=True)
    mock_db.execute.side_effect = [
        make_scalar_result(1),
        make_scalars_result([active_account]),
    ]
    repository = repository_type(mock_db, tenant_id=9)

    accounts, total = await repository.query_identity_select(
        search="staff",
        page=2,
        page_size=10,
    )

    assert accounts == [active_account]
    assert total == 1
    statements = [call.args[0] for call in mock_db.execute.await_args_list]
    assert len(statements) == 2

    for statement in statements:
        sql = str(statement.compile(dialect=postgresql.dialect()))
        assert f"{model.__tablename__}.is_active IS true" in sql
        assert f"{model.__tablename__}.is_deleted IS false" in sql
        assert f"{model.__tablename__}.tenant_id =" in sql
        assert "ILIKE" in sql

    page_sql = str(statements[1].compile(dialect=postgresql.dialect()))
    assert "LIMIT" in page_sql
    assert "OFFSET" in page_sql
