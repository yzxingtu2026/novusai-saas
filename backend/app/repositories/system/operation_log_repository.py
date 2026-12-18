"""
操作日志仓储 / Operation Log Repository

提供操作日志的数据访问操作
Provides operation log data access operations.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import and_, case, delete, false, func, or_, select
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql import Select

from app.core.base_repository import BaseRepository
from app.core.i18n import get_translations
from app.enums.log import UserTypeEnum
from app.models.system.operation_log import OperationLog
from app.operation_log_module_resolution import operation_log_module_for_search
from app.schemas.common.query import FilterOp, FilterRule, QuerySpec


def _matching_label_keys(labels: dict[str, Any], term: str) -> set[str]:
    return {
        key
        for key, label in labels.items()
        if isinstance(label, str) and term in label.casefold()
    }


class _VisibleActors(FilterRule):
    """Internal scope only. Public filters cannot supply organization membership."""

    field: str = "user_id"
    admin_ids: list[int]
    tenant_id: int | None = None
    user_org_ids: set[int] | None = None


class OperationLogRepository(BaseRepository[OperationLog]):
    """
    操作日志仓储 / Operation log repository.

    提供操作日志的数据访问方法，支持：
    - admin 作用域：平台管理员可查看所有日志
    - tenant 作用域：企业管理员仅可查看本企业日志
    """

    model = OperationLog

    @staticmethod
    def admin_visibility_filters(
        is_super: bool, subordinate_user_ids: list[int] | None = None
    ) -> list[FilterRule]:
        filters = [
            FilterRule(field="user_type", value=UserTypeEnum.ADMIN.value),
            FilterRule(field="tenant_id", op=FilterOp.isnull),
        ]
        if not is_super:
            filters.append(_VisibleActors(admin_ids=subordinate_user_ids or []))
        return filters

    @staticmethod
    def tenant_visibility_filters(
        tenant_id: int,
        is_owner: bool,
        subordinate_user_ids: list[int] | None = None,
        include_tenant_users: bool = True,
        visible_org_ids: set[int] | None = None,
    ) -> list[FilterRule]:
        user_types = [UserTypeEnum.TENANT_ADMIN.value]
        if include_tenant_users:
            user_types.append(UserTypeEnum.TENANT_USER.value)
        filters = [
            FilterRule(field="tenant_id", value=tenant_id),
            FilterRule(field="user_type", op=FilterOp.in_, value=user_types),
        ]
        if not is_owner:
            filters.append(
                _VisibleActors(
                    admin_ids=subordinate_user_ids or [],
                    tenant_id=tenant_id,
                    user_org_ids=visible_org_ids if include_tenant_users else None,
                )
            )
        return filters

    def visible_query(self, filters: list[FilterRule]) -> Select:
        query = select(self.model).where(self.model.is_deleted.is_(False))
        query = self._apply_filters(query, filters, self.get_allowed_fields(None))
        return self._apply_data_permission_if_needed(query)

    async def get_visible_by_id(
        self, log_id: int, filters: list[FilterRule]
    ) -> OperationLog | None:
        result = await self.db.execute(
            self.visible_query(filters).where(self.model.id == log_id)
        )
        return result.scalar_one_or_none()

    # 按 scope 限制可过滤字段
    _scope_fields = {
        # 平台管理员可过滤的字段 / Admin filterable fields
        "admin": {
            "id",
            "trace_id",
            "tenant_id",
            "user_type",
            "user_id",
            "username",
            "module",
            "action",
            "resource",
            "method",
            "path",
            "status_code",
            "response_code",
            "ip",
            "created_at",
        },
        # 企业管理员可过滤的字段（不包含 tenant_id）
        "tenant": {
            "id",
            "trace_id",
            "user_type",
            "user_id",
            "username",
            "module",
            "action",
            "resource",
            "method",
            "path",
            "status_code",
            "response_code",
            "ip",
            "created_at",
        },
    }

    def _module_for_search(self):
        return operation_log_module_for_search(
            module=self.model.module,
            resource=self.model.resource,
            path=self.model.path,
        )

    def _label_search(self, column: InstrumentedAttribute, rule: FilterRule):
        term = rule.value.casefold()
        translations = get_translations()
        enums = translations.get("enum", {})
        matches = [column.icontains(rule.value, autoescape=True)]
        if rule.field == "module":
            keys = _matching_label_keys(enums.get("log_module", {}), term)
            if term.isascii() and term.replace("_", "").isalnum():
                keys.add(term)
            if keys:
                matches.append(self._module_for_search().in_(sorted(keys)))
        else:
            actions = enums.get("operation", {})
            keys = _matching_label_keys(actions, term)
            if keys:
                matches.append(column.in_(sorted(keys)))
            module_actions = {}
            for module, labels in translations.get("action", {}).items():
                if not isinstance(labels, dict):
                    continue
                # 中文: 通用动作已有翻译时，列表优先显示通用翻译。
                # EN: The common action label takes precedence in the list.
                keys = _matching_label_keys(labels, term) - actions.keys()
                if keys:
                    module_actions[module] = column.in_(sorted(keys))
            if module_actions:
                matches.append(
                    case(module_actions, value=self._module_for_search(), else_=false())
                )
        return or_(*matches)

    def _actor_condition(self, scope: _VisibleActors):
        # Administrator IDs and end-user IDs come from independent tables.
        if scope.tenant_id is None:
            return self.model.user_id.in_(scope.admin_ids)

        admin = and_(
            self.model.user_type == UserTypeEnum.TENANT_ADMIN.value,
            self.model.user_id.in_(scope.admin_ids),
        )
        if not scope.user_org_ids:
            return admin

        from app.models.tenant.tenant_user import TenantUser

        visible_users = select(TenantUser.id).where(
            TenantUser.tenant_id == scope.tenant_id,
            TenantUser.is_deleted.is_(False),
            TenantUser.org_node_id.in_(scope.user_org_ids),
        )
        return or_(
            admin,
            and_(
                self.model.user_type == UserTypeEnum.TENANT_USER.value,
                self.model.user_id.in_(visible_users),
            ),
        )

    def _apply_filters(
        self,
        query: Select,
        rules: list[FilterRule],
        allowed_fields: dict[str, InstrumentedAttribute],
    ) -> Select:
        raw_filters = []
        for rule in rules:
            if isinstance(rule, _VisibleActors):
                query = query.where(self._actor_condition(rule))
            elif (
                rule.op == FilterOp.ilike
                and rule.field in {"module", "action"}
                and rule.field in allowed_fields
                and isinstance(rule.value, str)
                and rule.value
            ):
                query = query.where(
                    self._label_search(allowed_fields[rule.field], rule)
                )
            else:
                raw_filters.append(rule)
        return super()._apply_filters(query, raw_filters, allowed_fields)

    async def create_log(self, data: dict[str, Any]) -> OperationLog:
        """
        创建操作日志记录 / Create operation log record.

        Args:
            data: 日志数据字典

        Returns:
            创建的日志实例
        """
        return await self.create(data)

    async def query_tenant_logs(
        self,
        tenant_id: int,
        spec: QuerySpec,
    ) -> tuple[list[OperationLog], int]:
        """
        查询企业操作日志 / Query tenant operation logs.

        自动添加企业隔离过滤

        Args:
            tenant_id: 企业 ID
            spec: 查询规格

        Returns:
            (日志列表, 总数)
        """
        # 强制添加企业过滤 / Force tenant filter
        tenant_filter = FilterRule(field="tenant_id", value=tenant_id)

        return await self.query_list(
            spec=spec,
            scope="tenant",
            forced_filters=[tenant_filter],
        )

    async def delete_logs_by_ids(
        self,
        ids: list[int],
        soft: bool = True,
    ) -> int:
        """
        批量删除日志 / Batch delete logs.

        Args:
            ids: 日志 ID 列表
            soft: 是否软删除（默认 True）

        Returns:
            删除的记录数
        """
        return await self.delete_many(ids, soft=soft)

    async def delete_logs_before(
        self,
        before_date: datetime,
        tenant_id: int | None = None,
        hard_delete: bool = False,
    ) -> int:
        """
        删除指定日期之前的日志 / Delete logs before given date.

        用于日志清理任务

        Args:
            before_date: 日期阈值
            tenant_id: 企业 ID（可选，为空则删除所有企业）
            hard_delete: 是否硬删除

        Returns:
            删除的记录数
        """
        if hard_delete:
            stmt = delete(self.model).where(self.model.created_at < before_date)
            if tenant_id is not None:
                stmt = stmt.where(self.model.tenant_id == tenant_id)
        else:
            from sqlalchemy import update

            stmt = (
                update(self.model)
                .where(
                    self.model.created_at < before_date,
                    self.model.is_deleted.is_(False),
                )
                .values(is_deleted=True)
            )
            if tenant_id is not None:
                stmt = stmt.where(self.model.tenant_id == tenant_id)

        result = await self.db.execute(stmt)
        return result.rowcount

    async def get_stats_by_module(
        self,
        tenant_id: int | None = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """
        按模块统计日志数量 / Count logs by module.

        Args:
            tenant_id: 企业 ID（可选）
            start_date: 开始日期（可选）
            end_date: 结束日期（可选）

        Returns:
            统计结果列表 [{"module": "auth", "count": 100}, ...]
        """
        query = (
            select(self.model.module, func.count(self.model.id).label("count"))
            .where(self.model.is_deleted.is_(False))
            .group_by(self.model.module)
        )

        if tenant_id is not None:
            query = query.where(self.model.tenant_id == tenant_id)

        if start_date:
            query = query.where(self.model.created_at >= start_date)

        if end_date:
            query = query.where(self.model.created_at <= end_date)

        result = await self.db.execute(query)
        rows = result.all()

        return [{"module": row.module, "count": row.count} for row in rows]

    async def get_stats_by_action(
        self,
        tenant_id: int | None = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """
        按操作类型统计日志数量 / Count logs by action.

        Args:
            tenant_id: 企业 ID（可选）
            start_date: 开始日期（可选）
            end_date: 结束日期（可选）

        Returns:
            统计结果列表 [{"action": "create", "count": 50}, ...]
        """
        query = (
            select(self.model.action, func.count(self.model.id).label("count"))
            .where(self.model.is_deleted.is_(False))
            .group_by(self.model.action)
        )

        if tenant_id is not None:
            query = query.where(self.model.tenant_id == tenant_id)

        if start_date:
            query = query.where(self.model.created_at >= start_date)

        if end_date:
            query = query.where(self.model.created_at <= end_date)

        result = await self.db.execute(query)
        rows = result.all()

        return [{"action": row.action, "count": row.count} for row in rows]

    async def query_admin_logs_with_hierarchy(
        self,
        spec: QuerySpec,
        is_super: bool,
        subordinate_user_ids: list[int] | None = None,
    ) -> tuple[list[OperationLog], int]:
        """
        平台端带层级权限的日志查询 / Admin logs query with hierarchy.

        Args:
            spec: 查询规格
            is_super: 是否超级管理员
            subordinate_user_ids: 下属用户 ID 列表（非超管时必须）

        Returns:
            (日志列表, 总数)
        """
        # 强制只查看平台端日志 / Restrict to admin-side logs
        return await self.query_list(
            spec=spec,
            scope="admin",
            forced_filters=self.admin_visibility_filters(
                is_super, subordinate_user_ids
            ),
        )

    async def query_tenant_logs_with_hierarchy(
        self,
        tenant_id: int,
        spec: QuerySpec,
        is_owner: bool,
        subordinate_user_ids: list[int] | None = None,
        include_tenant_users: bool = True,
        visible_org_ids: set[int] | None = None,
    ) -> tuple[list[OperationLog], int]:
        """
        企业端带层级权限的日志查询 / Tenant logs query with hierarchy.

        Args:
            tenant_id: 企业 ID
            spec: 查询规格
            is_owner: 是否企业所有者
            subordinate_user_ids: 下属用户 ID 列表（非所有者时必须）
            include_tenant_users: 是否包含企业普通用户日志
            visible_org_ids: 普通管理员可见的企业用户组织范围

        Returns:
            (日志列表, 总数)
        """
        return await self.query_list(
            spec=spec,
            scope="tenant",
            forced_filters=self.tenant_visibility_filters(
                tenant_id,
                is_owner,
                subordinate_user_ids,
                include_tenant_users,
                visible_org_ids,
            ),
        )


__all__ = ["OperationLogRepository"]
