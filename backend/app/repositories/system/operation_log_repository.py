"""
操作日志仓储 / Operation Log Repository

提供操作日志的数据访问操作
Provides operation log data access operations.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import and_, case, delete, func, not_, or_, select, true

from app.core.base_repository import BaseRepository
from app.enums.log import UserTypeEnum
from app.models.system.operation_log import OperationLog
from app.operation_log_module_resolution import (
    _INVALID_MODULE_VALUES,
    _MODULE_VALUE_ALIASES,
    _PATH_PREFIX_MODULE_ALIASES,
    _ROUTE_MODULE_ALIASES,
)
from app.operation_log_translation import (
    iter_translated_module_actions,
    iter_translated_operation_log_actions,
    iter_translated_operation_log_modules,
)
from app.schemas.common.query import FilterOp, FilterRule, QuerySpec


class OperationLogRepository(BaseRepository[OperationLog]):
    """
    操作日志仓储 / Operation log repository.

    提供操作日志的数据访问方法，支持：
    - admin 作用域：平台管理员可查看所有日志
    - tenant 作用域：企业管理员仅可查看本企业日志
    """

    model = OperationLog

    @staticmethod
    def _escaped_ilike_pattern(value: Any) -> str:
        escaped = str(value).replace("%", r"\%").replace("_", r"\_")
        return f"%{escaped}%"

    @staticmethod
    def _sql_raw_normalize_token(column):
        """Normalize a token before applying the resolver's alias table."""
        normalized = func.regexp_replace(
            func.lower(func.trim(column)),
            "[^a-z0-9]+",
            "_",
            "g",
        )
        normalized = func.btrim(normalized, "_")
        return case((normalized == "", None), else_=normalized)

    @classmethod
    def _sql_apply_module_aliases(cls, normalized):
        return case(
            *[
                (normalized == source, target)
                for source, target in _MODULE_VALUE_ALIASES.items()
            ],
            else_=normalized,
        )

    @classmethod
    def _sql_normalize_token(cls, column):
        """Mirror normalize_operation_log_module in a PostgreSQL expression."""
        return cls._sql_apply_module_aliases(cls._sql_raw_normalize_token(column))

    def _path_module_expression(self, route_module=None):
        path = self.model.path
        prefix_cases = []
        for prefix, module in _PATH_PREFIX_MODULE_ALIASES:
            if prefix.endswith("/"):
                prefix_cases.append((path.startswith(prefix), module))
            else:
                prefix_cases.append(
                    (
                        or_(path == prefix, path.startswith(f"{prefix}/")),
                        module,
                    )
                )

        # After known prefixes, mirror infer_operation_log_module_from_path by
        # removing route-scope segments and taking the first remaining segment.
        if route_module is None:
            remaining = func.regexp_replace(
                func.coalesce(path, ""),
                r"^/?(?:(?:api|internal|v1|v2|ws|admin|tenant|user|public|[0-9]+|\{[^/]+\})/)*",
                "",
            )
            route_segment = func.split_part(remaining, "/", 1)
            route_module = self._sql_normalize_token(route_segment)
        else:
            route_module = self._sql_apply_module_aliases(route_module)
        route_module = case(
            *[
                (route_module == source, target)
                for source, target in _ROUTE_MODULE_ALIASES.items()
            ],
            (
                route_module.endswith("ies"),
                func.substr(route_module, 1, func.length(route_module) - 3) + "y",
            ),
            (
                and_(
                    route_module.endswith("s"),
                    not_(route_module.endswith("ss")),
                    not_(route_module.endswith("us")),
                ),
                func.substr(route_module, 1, func.length(route_module) - 1),
            ),
            else_=route_module,
        )
        return case(*prefix_cases, else_=route_module)

    def _operation_log_tokens(self):
        remaining = func.regexp_replace(
            func.coalesce(self.model.path, ""),
            r"^/?(?:(?:api|internal|v1|v2|ws|admin|tenant|user|public|[0-9]+|\{[^/]+\})/)*",
            "",
        )
        return (
            select(
                self._sql_raw_normalize_token(self.model.module).label("module"),
                self._sql_raw_normalize_token(
                    func.split_part(func.coalesce(self.model.resource, ""), ":", 1)
                ).label("resource"),
                self._sql_raw_normalize_token(func.split_part(remaining, "/", 1)).label(
                    "path"
                ),
            )
            .correlate(self.model)
            .lateral("operation_log_tokens")
        )

    def _effective_module_expression(self, tokens):
        module = self._sql_apply_module_aliases(tokens.c.module)
        resource = self._sql_apply_module_aliases(tokens.c.resource)
        invalid_values = tuple(_INVALID_MODULE_VALUES)
        explicit_module = and_(
            self.model.module.is_not(None),
            func.trim(self.model.module) != "",
        )
        explicit_valid = and_(
            module.is_not(None),
            not_(module.in_(invalid_values)),
        )
        resource_valid = and_(
            resource.is_not(None),
            resource != "",
            not_(resource.in_(invalid_values)),
        )
        return case(
            (explicit_module, case((explicit_valid, module), else_=None)),
            (resource_valid, resource),
            else_=self._path_module_expression(tokens.c.path),
        )

    def _translated_module_codes(self, pattern: str) -> list[str]:
        return [
            code
            for code, label in iter_translated_operation_log_modules()
            if pattern.casefold() in label.casefold()
        ]

    def _translated_action_codes(
        self, pattern: str
    ) -> tuple[list[str], list[tuple[str, str]]]:
        generic_translations = list(iter_translated_operation_log_actions())
        generic_codes = [
            action
            for action, label in generic_translations
            if pattern.casefold() in label.casefold()
        ]
        generic_code_set = {
            action for action, label in generic_translations if label != action
        }
        module_actions = [
            (module, action)
            for module, action, label in iter_translated_module_actions()
            if action not in generic_code_set and pattern.casefold() in label.casefold()
        ]
        return generic_codes, module_actions

    def _apply_operation_log_label_filter(
        self,
        query,
        rule: FilterRule,
        module_expression,
    ):
        pattern = self._escaped_ilike_pattern(rule.value)
        if rule.field == "module":
            predicates = [
                self.model.module.ilike(pattern, escape="\\"),
                module_expression.ilike(pattern, escape="\\"),
            ]
            translated_codes = self._translated_module_codes(str(rule.value))
            if translated_codes:
                predicates.append(module_expression.in_(translated_codes))
        else:
            generic_actions, module_actions = self._translated_action_codes(
                str(rule.value)
            )
            predicates = [self.model.action.ilike(pattern, escape="\\")]
            predicates.extend(self.model.action == action for action in generic_actions)
            actions_by_module: dict[str, list[str]] = {}
            for module, action in module_actions:
                actions_by_module.setdefault(module, []).append(action)
            predicates.extend(
                and_(
                    module_expression == module,
                    self.model.action.in_(actions),
                )
                for module, actions in actions_by_module.items()
            )
        return query.where(or_(*predicates))

    def _apply_filters(self, query, rules, allowed_fields):
        label_rules = [
            rule
            for rule in rules
            if rule.field in {"module", "action"}
            and rule.op in {FilterOp.like, FilterOp.ilike}
        ]
        if not label_rules:
            return super()._apply_filters(query, rules, allowed_fields)

        regular_rules = [rule for rule in rules if rule not in label_rules]
        query = super()._apply_filters(query, regular_rules, allowed_fields)
        tokens = self._operation_log_tokens()
        query = query.join(tokens, true())
        module_expression = self._effective_module_expression(tokens)
        resolved_module = (
            select(module_expression.label("resolved_module"))
            .correlate(self.model, tokens)
            .lateral("resolved_operation_log_module")
        )
        query = query.join(resolved_module, true())
        module_expression = resolved_module.c.resolved_module
        for rule in label_rules:
            if rule.field not in allowed_fields:
                raise ValueError("errors.filters.unknown_field")
            query = self._apply_operation_log_label_filter(
                query,
                rule,
                module_expression,
            )
        return query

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
        user_type_filter = FilterRule(
            field="user_type",
            value=UserTypeEnum.ADMIN.value,
        )
        forced_filters = [user_type_filter]

        # 非超管需要限制只能看下属的日志 / Non-super: subordinates only
        if not is_super and subordinate_user_ids is not None:
            user_id_filter = FilterRule(
                field="user_id",
                op=FilterOp.in_,
                value=subordinate_user_ids,
            )
            forced_filters.append(user_id_filter)

        return await self.query_list(
            spec=spec,
            scope="admin",
            forced_filters=forced_filters,
        )

    async def query_tenant_logs_with_hierarchy(
        self,
        tenant_id: int,
        spec: QuerySpec,
        is_owner: bool,
        subordinate_user_ids: list[int] | None = None,
        include_tenant_users: bool = True,
    ) -> tuple[list[OperationLog], int]:
        """
        企业端带层级权限的日志查询 / Tenant logs query with hierarchy.

        Args:
            tenant_id: 企业 ID
            spec: 查询规格
            is_owner: 是否企业所有者
            subordinate_user_ids: 下属用户 ID 列表（非所有者时必须）
            include_tenant_users: 是否包含企业普通用户日志

        Returns:
            (日志列表, 总数)
        """
        # 强制企业隔离 / Enforce tenant isolation
        tenant_filter = FilterRule(field="tenant_id", value=tenant_id)

        # 限制只查看企业端日志（tenant_admin / tenant_user）
        allowed_user_types = [UserTypeEnum.TENANT_ADMIN.value]
        if include_tenant_users:
            allowed_user_types.append(UserTypeEnum.TENANT_USER.value)

        user_type_filter = FilterRule(
            field="user_type",
            op=FilterOp.in_,
            value=allowed_user_types,
        )

        forced_filters = [tenant_filter, user_type_filter]

        # 非所有者需要限制只能看下属的日志 / Non-owner: subordinates only
        if not is_owner and subordinate_user_ids is not None:
            user_id_filter = FilterRule(
                field="user_id",
                op=FilterOp.in_,
                value=subordinate_user_ids,
            )
            forced_filters.append(user_id_filter)

        return await self.query_list(
            spec=spec,
            scope="tenant",
            forced_filters=forced_filters,
        )


__all__ = ["OperationLogRepository"]
