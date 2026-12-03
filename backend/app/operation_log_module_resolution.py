"""Operation-log module resolution helpers.

中文: 操作日志模块解析只在字段缺失时推断，显式坏值不做路径或资源修复。
EN: Operation-log module resolution only infers missing fields; explicit bad
values are not repaired from paths or resources.
"""

from __future__ import annotations

import re

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.sql import ColumnElement, SQLColumnExpression

_ROUTE_SCOPE_SEGMENTS = {"admin", "tenant", "user", "public"}
_ROUTE_NON_MODULE_SEGMENTS = {"api", "internal", "v1", "v2", "ws"}
_INVALID_MODULE_VALUES = _ROUTE_SCOPE_SEGMENTS | {"api", "v1", "v2", "w"}
_MODULE_VALUE_ALIASES = {
    "admins": "admin_user",
    "ai_action_logs": "ai_action_log",
    "ai_agents": "ai_agent",
    "ai_api_keys": "ai_api_key",
    "ai_call_logs": "ai_call_log",
    "ai_knowledge_bases": "ai_knowledge_base",
    "ai_models": "ai_model",
    "ai_providers": "ai_provider",
    "ai_skill_packages": "ai_skill_package",
    "ai_skills": "ai_skill",
    "cache": "cache_management",
    "dashboards": "dashboard",
    "knowledge_bases": "knowledge_base",
    "notification_preferences": "notification",
    "notifications": "notification",
    "preferences": "preference",
    "plugin_assets": "plugin",
    "plugin_icons": "plugin",
    "plugin_public_assets": "plugin",
    "plugins": "plugin",
}
_ROUTE_MODULE_ALIASES = {
    "analytics": "analytics",
    "admin_users": "admin_user",
    "email_logs": "email_log",
    "notification_templates": "notification_template",
    "operation_logs": "operation_log",
    "periodic_tasks": "periodic_task",
    "plugin_assets": "plugin",
    "plugin_icons": "plugin",
    "plugin_public_assets": "plugin",
    "system_logs": "system_log",
    "task_logs": "task_log",
    "tenant_admins": "tenant_admin",
    "tenant_users": "tenant_user",
}
_PATH_PREFIX_MODULE_ALIASES = (
    ("/api/public/platform/config", "platform_config"),
    ("/api/public/tenant/config", "tenant_config"),
    ("/api/public/attachments/", "attachment"),
    ("/api/public/captcha/", "captcha"),
    ("/api/public/health", "health"),
    ("/api/public/tenant/legal", "legal"),
    ("/plugin-assets/", "plugin"),
    ("/plugin-icons/", "plugin"),
    ("/plugin-public-assets/", "plugin"),
    ("/admin/dashboard/", "dashboard"),
    ("/tenant/dashboard/", "dashboard"),
    ("/admin/preferences/", "preference"),
    ("/tenant/preferences/", "preference"),
    ("/admin/notification-preferences/", "notification"),
    ("/tenant/notification-preferences/", "notification"),
    ("/admin/auth/", "auth"),
    ("/tenant/auth/", "auth"),
    ("/api/user/auth/", "auth"),
    ("/tenant/login", "auth"),
    ("/admin/ws/", "presence"),
    ("/tenant/ws/", "presence"),
    ("/admin/analytics/", "analytics"),
    ("/tenant/analytics/", "analytics"),
    ("/api/user/permissions/", "user_permission"),
    ("/api/user/ai/agent-chat", "user_agent_chat"),
    ("/api/user/ai/agents", "user_agents"),
    ("/api/admin/login", "auth"),
    ("/admin/ai/agents", "ai_agent"),
    ("/admin/ai/skill-packages", "ai_skill_package"),
    ("/tenant/ai/agents", "agent"),
    ("/tenant/ai/skill-packages", "skill_package"),
    ("/admin/ai/skill-registry", "ai_skill_registry"),
    ("/admin/ai/platform-tools", "ai_platform_tool"),
    ("/admin/ai/table-policies", "ai_table_policy"),
    ("/tenant/ai/table-policies", "ai_table_policy_override"),
    ("/admin/ai/agent-assignments", "agent_assignment"),
    ("/admin/ai/tools", "ai_tool"),
    ("/tenant/ai/tools", "agent_tool"),
    ("/tenant/ai/agent-assignments", "tenant_agent_assignment"),
    ("/admin/monitoring/", "system_monitoring"),
    ("/admin/files/", "attachment"),
    ("/tenant/menus", "permission"),
    ("/tenant/subscription", "subscription"),
    ("/tenant/announcements", "announcement"),
    ("/tenant/workflows", "workflow"),
    ("/admin/articles", "article"),
)
_MODULE_SEPARATOR_RE = re.compile(r"[^a-z0-9]+")
_ROUTE_IGNORED_MODULES = _ROUTE_SCOPE_SEGMENTS | _ROUTE_NON_MODULE_SEGMENTS
# 中文: SQL 使用与 Python str.strip() 相同的空白字符。
# EN: Use the same whitespace as Python str.strip() in the SQL fallback.
_MODULE_WHITESPACE = (
    "\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)


def normalize_operation_log_module(module: str | None) -> str | None:
    """Normalize a module/resource token into a stable snake_case identifier."""
    if not module:
        return None

    normalized = _MODULE_SEPARATOR_RE.sub("_", str(module).strip().lower()).strip("_")
    if not normalized:
        return None
    return _MODULE_VALUE_ALIASES.get(normalized, normalized)


def _match_path_prefix_module(path: str) -> str | None:
    normalized_path = path.rstrip("/") or path
    for prefix, module in _PATH_PREFIX_MODULE_ALIASES:
        if prefix.endswith("/"):
            if normalized_path.startswith(prefix):
                return module
            continue
        if normalized_path == prefix or normalized_path.startswith(f"{prefix}/"):
            return module
    return None


def _singularize_route_module(module: str) -> str:
    alias = _ROUTE_MODULE_ALIASES.get(module)
    if alias:
        return alias

    if module.endswith("ies") and len(module) > 3:
        return f"{module[:-3]}y"

    if module.endswith("s") and not module.endswith(("ss", "us")):
        return module[:-1]

    return module


def infer_operation_log_module_from_path(path: str | None) -> str | None:
    """Infer a module name from a request path when the row did not store one."""
    if not path:
        return None

    if matched_module := _match_path_prefix_module(path):
        return matched_module

    segments = [segment for segment in path.split("/") if segment]
    if not segments:
        return None

    for segment in segments:
        if (
            not segment
            or segment.isdigit()
            or (segment.startswith("{") and segment.endswith("}"))
        ):
            continue

        normalized = normalize_operation_log_module(segment)
        if not normalized or normalized in _ROUTE_IGNORED_MODULES:
            continue

        return _singularize_route_module(normalized)

    return None


def resolve_operation_log_module(
    *,
    module: str | None,
    resource: str | None,
    path: str | None,
) -> str | None:
    """Resolve the module code for current operation-log writes and projections."""
    normalized_module = normalize_operation_log_module(module)
    module_was_provided = module is not None and str(module).strip() != ""
    if module_was_provided:
        if normalized_module and normalized_module not in _INVALID_MODULE_VALUES:
            return normalized_module
        return None

    if resource:
        resource_prefix = normalize_operation_log_module(resource.partition(":")[0])
        if resource_prefix and resource_prefix not in _INVALID_MODULE_VALUES:
            return resource_prefix

    return infer_operation_log_module_from_path(path)


def _normalized_sql_module(
    value: SQLColumnExpression[str | None],
) -> ColumnElement[str | None]:
    normalized = func.nullif(
        func.btrim(
            func.regexp_replace(
                func.lower(value), _MODULE_SEPARATOR_RE.pattern, "_", "g"
            ),
            "_",
        ),
        "",
    )
    return case(_MODULE_VALUE_ALIASES, value=normalized, else_=normalized)


def _valid_sql_module(
    value: SQLColumnExpression[str | None],
) -> ColumnElement[str | None]:
    normalized = _normalized_sql_module(value)
    return case((normalized.not_in(sorted(_INVALID_MODULE_VALUES)), normalized))


def _infer_sql_module_from_path(
    path: SQLColumnExpression[str],
) -> ColumnElement[str | None]:
    # 中文: 按与响应序列化相同的顺序匹配路径前缀和首个有效片段。
    # EN: Match path prefixes and the first eligible segment in serializer order.
    clean_path = func.rtrim(path, "/")
    prefixes = []
    for prefix, module in _PATH_PREFIX_MODULE_ALIASES:
        if prefix.endswith("/"):
            matches = clean_path.startswith(prefix, autoescape=True)
        else:
            matches = or_(
                clean_path == prefix,
                clean_path.startswith(f"{prefix}/", autoescape=True),
            )
        prefixes.append((matches, module))

    parts = (
        func.unnest(func.string_to_array(path, "/"))
        .table_valued("segment", with_ordinality="position")
        .render_derived()
    )
    segment = parts.c.segment
    normalized = _normalized_sql_module(segment)
    singular = case(
        (
            and_(normalized.endswith("ies"), func.length(normalized) > 3),
            func.concat(func.left(normalized, -3), "y"),
        ),
        (
            and_(
                normalized.endswith("s"),
                ~normalized.endswith("ss"),
                ~normalized.endswith("us"),
            ),
            func.left(normalized, -1),
        ),
        else_=normalized,
    )
    generic = (
        select(case(_ROUTE_MODULE_ALIASES, value=normalized, else_=singular))
        .where(
            normalized.not_in(sorted(_ROUTE_IGNORED_MODULES)),
            ~segment.regexp_match(r"^[[:digit:]]+$"),
            ~and_(segment.startswith("{"), segment.endswith("}")),
        )
        .order_by(parts.c.position)
        .limit(1)
        .scalar_subquery()
    )
    return case(*prefixes, else_=generic)


def operation_log_module_for_search(
    *,
    module: SQLColumnExpression[str | None],
    resource: SQLColumnExpression[str | None],
    path: SQLColumnExpression[str],
) -> ColumnElement[str | None]:
    """中文: 在 PostgreSQL 中解析显示用模块，供筛选和分页使用。
    EN: Resolve the displayed module in PostgreSQL before filtering and pagination.
    """
    return case(
        (func.btrim(module, _MODULE_WHITESPACE) != "", _valid_sql_module(module)),
        else_=func.coalesce(
            _valid_sql_module(func.split_part(resource, ":", 1)),
            _infer_sql_module_from_path(path),
        ),
    )


__all__ = [
    "infer_operation_log_module_from_path",
    "normalize_operation_log_module",
    "operation_log_module_for_search",
    "resolve_operation_log_module",
]
