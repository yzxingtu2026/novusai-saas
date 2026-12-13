"""Active account filters for tenant identity selectors."""

from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.models.tenant.tenant_admin import TenantAdmin
from app.repositories.tenant.tenant_admin_repository import TenantAdminRepository
from tests.services.conftest import make_scalar_result, make_scalars_result


@pytest.mark.asyncio
async def test_tenant_admin_identity_select_queries_only_active_accounts(mock_db):
    active_account = SimpleNamespace(id=17, is_active=True)
    mock_db.execute.side_effect = [
        make_scalar_result(1),
        make_scalars_result([active_account]),
    ]
    repository = TenantAdminRepository(mock_db, tenant_id=9)

    accounts, total = await repository.query_identity_select(
        search="staff",
        page=2,
        page_size=10,
    )

    assert accounts == [active_account]
    assert total == 1
    statements = [call.args[0] for call in mock_db.execute.await_args_list]
    assert len(statements) == 2
    table_name = TenantAdmin.__tablename__

    for statement in statements:
        sql = str(statement.compile(dialect=postgresql.dialect()))
        assert f"{table_name}.is_active IS true" in sql
        assert f"{table_name}.is_deleted IS false" in sql
        assert f"{table_name}.tenant_id =" in sql
