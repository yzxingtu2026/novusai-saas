"""
Audit Log Middleware / 审计日志中间件

Intercepts all API requests and records operation logs to database.
拦截所有 API 请求，记录操作日志到数据库。
"""

import asyncio
import json
import re
import time
from contextlib import suppress
from typing import Any

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.domains import normalize_hostname
from app.core.logging import get_logger
from app.core.rate_limit import resolve_client_ip
from app.core.security import (
    TOKEN_SCOPE_ADMIN,
    TOKEN_SCOPE_TENANT_ADMIN,
    TOKEN_SCOPE_TENANT_USER,
    TOKEN_TYPE_ACCESS,
    get_token_payload,
)
from app.enums.log import UserTypeEnum
from app.login_provider.domain_proof_validation import valid_proof_filename
from app.middleware.trace import extract_optional_trace_id

# Path prefixes excluded from logging / 不记录日志的路径前缀
EXCLUDED_PATHS = [
    "/health",
    "/ready",
    "/metrics",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon.ico",
]

# Path patterns excluded from logging / 不记录日志的路径正则
EXCLUDED_PATTERNS = [
    re.compile(r"^/static/"),
    re.compile(r"^/assets/"),
]

# Sensitive fields (need masking) / 敏感字段（需要脱敏）
SENSITIVE_FIELDS = {
    "corp_secret",
    "authorization",
    "aes_key",
    "app_key",
    "captcha",
    "challenge_material",
    "challenge_response",
    "challenge_submission",
    "content_base64",
    "cookie",
    "cookies",
    "credential",
    "credentials",
    "mfa",
    "one_time_code",
    "otp",
    "password",
    "password_hash",
    "old_password",
    "new_password",
    "confirm_password",
    "session",
    "sms_code",
    "storage_state",
    "token",
    "access_token",
    "access_key_id",
    "secret_id",
    "refresh_token",
    "sign",
    "signature",
    "exp",
    "jwt",
    "preview_jwt",
    "preview_token",
    "short_token",
    "secret",
    "secret_ref",
    "secrets",
    "secret_refs",
    "secret_refs_json",
    "api_key",
    "secret_key",
    "private_key",
    "signing_key",
    "verification_code",
    "progress_token",
    "verification_url",
    "webhook_url",
    "passwd",
    "dsn",
    "apikey",
    "proxy_authorization",
    "set_cookie",
    "otp_code",
    "one_time_password",
    "secret_updates",
}

SENSITIVE_FIELD_SUFFIXES = (
    "_key",
    "_token",
    "_jwt",
    "_secret",
    "_signature",
    "_webhook_url",
)

# HTTP method to action type mapping (fallback only) / HTTP 方法到操作类型的映射
METHOD_ACTION_MAP = {
    "GET": "query",
    "POST": "create",
    "PUT": "update",
    "PATCH": "update",
    "DELETE": "delete",
}

# Special path action type mapping / 特殊路径的操作类型映射
SPECIAL_PATH_ACTIONS = {
    "/auth/login": "login",
    "/auth/logout": "logout",
    "/export": "export",
    "/import": "import",
}

_DOMAIN_PROOF_UPLOAD_PATHS = {
    "/admin/login-provider/domain-proof",
    "/tenant/login-provider/domain-proof",
}


def _domain_proof_audit_metadata(body: Any) -> dict[str, str]:
    if not isinstance(body, dict):
        return {}
    metadata = {}
    host = body.get("host")
    if isinstance(host, str) and len(host) <= 253:
        with suppress(ValueError):
            metadata["host"] = normalize_hostname(host)
    filename = body.get("filename")
    if isinstance(filename, str) and valid_proof_filename(filename):
        metadata["filename"] = filename
    return metadata


def should_log_request(path: str, method: str) -> bool:
    """
    Check if this request should be logged / 判断是否应该记录该请求

    Args:
        path: Request path / 请求路径
        method: HTTP method / HTTP 方法

    Returns:
        Whether to log / 是否记录
    """
    # OPTIONS requests not logged / OPTIONS 请求不记录
    if method == "OPTIONS":
        return False

    # Root document request is not an auditable business operation / 根路径文档请求不属于业务操作日志
    if path == "/":
        return False

    # Excluded path prefixes / 排除的路径前缀
    for excluded in EXCLUDED_PATHS:
        if path == excluded or path.startswith(excluded + "/"):
            return False

    # Excluded path patterns / 排除的路径正则
    return all(not pattern.match(path) for pattern in EXCLUDED_PATTERNS)


def sanitize_body(body: dict | list | Any) -> dict | list | Any:
    """
    Sanitize sensitive fields in request body / 脱敏请求体中的敏感字段

    Args:
        body: Original request body / 原始请求体

    Returns:
        Sanitized request body / 脱敏后的请求体
    """
    return sanitize_mapping(body)


def normalize_audit_field_name(key: object) -> str:
    """中文: 统一审计字段名归一化。

    EN: Normalize field names so audit redaction matches API naming styles.
    """
    value = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", str(key).strip())
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value)
    return value.lower().replace("-", "_")


def is_sensitive_field(key: str) -> bool:
    """中文: 统一判断写入审计日志前必须脱敏的字段。

    EN: Centralize field checks that must be redacted before audit writes.
    """
    normalized = normalize_audit_field_name(key)
    if normalized in SENSITIVE_FIELDS:
        return True
    return any(normalized.endswith(suffix) for suffix in SENSITIVE_FIELD_SUFFIXES)


def sanitize_mapping(
    data: dict | list | Any, *, _headers: bool = False
) -> dict | list | Any:
    """中文: 对结构化审计载荷递归脱敏。

    EN: Recursively redact sensitive fields in structured audit payloads.
    """
    if isinstance(data, dict):
        result = {}
        for key, value in data.items():
            if is_sensitive_field(str(key)):
                result[key] = "***"
            elif isinstance(value, (dict, list)):
                result[key] = sanitize_mapping(
                    value,
                    _headers=normalize_audit_field_name(key)
                    in {"headers", "request_headers", "response_headers"},
                )
            else:
                result[key] = value
        return result
    if isinstance(data, list):
        return [
            [item[0], "***"]
            if _headers
            and isinstance(item, list)
            and len(item) == 2
            and isinstance(item[0], str)
            and is_sensitive_field(item[0])
            else sanitize_mapping(item)
            for item in data
        ]
    return data


def extract_permission_from_route(
    scope: Scope,
) -> tuple[str | None, str | None, str | None]:
    """
    Extract permission info from FastAPI route / 从 FastAPI 路由提取权限信息

    Matches current request route to get resource and action from permission decorators.
    通过匹配当前请求的路由，获取权限装饰器定义的 resource 和 action。

    Args:
        scope: ASGI scope

    Returns:
        (module, action, resource) tuple / 元组
        - module: Business module / 业务模块 (e.g. organization, tenant)
        - action: Action type / 操作类型 (e.g. create, update)
        - resource: Full permission code / 完整权限码 (e.g. organization:create)
    """
    from starlette.routing import Match

    endpoint = scope.get("endpoint")
    if endpoint is not None:
        methods = getattr(scope.get("route"), "methods", None)
        if methods and scope.get("method") not in methods:
            return None, None, None
        return _permission_metadata(endpoint)

    for route in getattr(scope.get("app"), "routes", ()):
        match, child_scope = route.matches(scope)
        if match == Match.FULL:
            endpoint = child_scope.get("endpoint") or getattr(route, "endpoint", None)
            metadata = _permission_metadata(endpoint)
            if metadata[0] is not None:
                return metadata

    return None, None, None


def _permission_metadata(endpoint: Any) -> tuple[str | None, str | None, str | None]:
    resource = getattr(endpoint, "_permission_resource", None)
    attributes = getattr(endpoint, "_permission_action", None)
    if not resource or not isinstance(attributes, dict):
        return None, None, None
    action = attributes.get("action")
    return resource, action, f"{resource}:{action}" if action else None


def get_special_action(path: str) -> str | None:
    """
    Check if path matches special action type / 检查路径是否匹配特殊操作类型

    Args:
        path: Request path / 请求路径

    Returns:
        Special action type or None / 特殊操作类型或 None
    """
    for pattern, action in SPECIAL_PATH_ACTIONS.items():
        if pattern in path:
            return action
    return None


def get_client_ip(scope: Scope) -> str | None:
    client = scope.get("client")
    if not client:
        return None
    headers = Headers(scope=scope)
    return resolve_client_ip(
        client[0],
        headers.get("x-forwarded-for"),
        headers.get("x-real-ip"),
    )


_DEFERRED_SERVER_ERROR_AUDIT = "novusai.audit.server_error"
_AUDIT_WAIT_TIMEOUT = 2.0
_AUDIT_IDENTITY_TIMEOUT = 0.5
_MAX_RESPONSE_ENVELOPE_BYTES = 1024 * 1024
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_READ_ACTIONS = {"detail", "export", "list", "query", "read", "search", "tree"}
_READ_RESOURCES = {"codegen:preview", "codegen:validate"}


def _request_trace_id(scope: Scope) -> str | None:
    return extract_optional_trace_id(getattr(Request(scope).state, "trace_id", None))


def _should_hold_response(
    scope: Scope, message: Message, headers: Headers, is_json: bool
) -> bool:
    status = message["status"]
    if (
        scope.get("method") not in _WRITE_METHODS
        or not 200 <= status < 300
        or message.get("trailers")
        or not (
            status in {204, 205}
            or headers.get("content-length") == "0"
            or (is_json and "content-length" in headers)
        )
    ):
        return False

    _, action, resource = extract_permission_from_route(scope)
    return action not in _READ_ACTIONS and resource not in _READ_RESOURCES


def _capture_response_envelope(body: bytes, response_info: dict[str, Any]) -> None:
    try:
        envelope = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return
    if isinstance(envelope, dict):
        response_info["response_code"] = envelope.get("code")
        response_info["response_message"] = envelope.get("message")


async def complete_server_error_audit(
    scope: Scope, response: JSONResponse | None
) -> None:
    """中文: 用外层错误响应完成一条审计记录。

    EN: Complete one audit from the outer server-error response.
    """
    complete = scope.pop(_DEFERRED_SERVER_ERROR_AUDIT, None)
    if complete is not None:
        try:
            await complete(response)
        except Exception:
            get_logger(__name__).warning("Could not complete operation audit")


class AuditLogMiddleware:
    """
    Audit Log Middleware (ASGI implementation).
    审计日志中间件（ASGI 实现）。

    功能 / Features：
    1. 拦截所有 API 请求 / Intercept all API requests
    2. 记录请求/响应信息 / Record request/response info
    3. 从 Token 解析用户信息 / Parse user info from Token
    4. 请求体脱敏处理 / Sanitize request body
    5. 普通写操作在响应前有限等待审计 / Bounded audit wait for ordinary writes
    """

    def __init__(self, app: ASGIApp, *, defer_server_errors: bool = False) -> None:
        self.app = app
        self.defer_server_errors = defer_server_errors

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        scope.setdefault("state", {})

        # Get request info / 获取请求信息
        path = scope.get("path", "")
        method = scope.get("method", "")

        # Check if logging needed / 判断是否需要记录
        if not should_log_request(path, method):
            await self.app(scope, receive, send)
            return

        # Record start time / 记录开始时间
        start_time = time.time()

        # Collect request info / 收集请求信息
        request_info = await self._collect_request_info(scope, receive)

        # For collecting response info / 用于收集响应信息
        response_info: dict[str, Any] = {
            "status_code": None,
            "response_code": None,
            "response_message": None,
        }

        # Wrap receive to allow multiple body reads / 包装 receive 以允许多次读取请求体
        body_parts: list[bytes] = request_info.get("_body_parts", [])
        body_index = 0
        _http_request_done = [False]

        # Key distinction: _collect_request_info only calls original receive() for POST/PUT/PATCH. / 要点：仅 POST/PUT/PATCH 消费原始 receive
        # For GET/DELETE/HEAD etc., original receive() was never consumed,
        # still holds the real http.request message.
        #
        # Bug scenario (before fix):
        #   1. wrapped_receive 1st call → body_parts=[] → synthesize http.request(body=b"")
        #   2. SSE disconnect detection calls again → pass-through to original receive() → returns real http.request
        #   3. Starlette receives 2nd http.request → RuntimeError: Unexpected message received
        #
        # Fix: for methods where original receive was not consumed, pass-through the real message
        # instead of synthesizing empty body. This way Starlette only gets one http.request.
        _body_consumed_from_source = method in ("POST", "PUT", "PATCH")

        async def wrapped_receive() -> Message:
            nonlocal body_index
            if body_parts and body_index < len(body_parts):
                chunk = body_parts[body_index]
                body_index += 1
                more = body_index < len(body_parts)
                if not more:
                    _http_request_done[0] = True
                return {
                    "type": "http.request",
                    "body": chunk,
                    "more_body": more,
                }
            if not _http_request_done[0]:
                _http_request_done[0] = True
                if _body_consumed_from_source:
                    # POST/PUT/PATCH: body already consumed by _collect_request_info,
                    # synthesize empty body end message to prevent route handler from hanging.
                    # / 请求体已读完，合成空包尾防止挂起
                    return {"type": "http.request", "body": b"", "more_body": False}
                else:
                    # GET/DELETE etc.: original receive() was never called,
                    # pass-through returns real http.request to avoid duplicate messages.
                    # / GET 等未消费 receive，直通真实消息防重复
                    return await receive()
            # http.request 已交付完毕，pass-through 供断连检测（返回 http.disconnect 等）
            # http.request delivered, pass-through for disconnect detection (http.disconnect etc.)
            return await receive()

        # Wrap send to capture response info / 包装 send 以捕获响应信息
        response_body_parts: list[bytes] = []
        response_body_size = 0
        capture_envelope = True
        held_start: Message | None = None
        held_body: Message | None = None
        response_started = False

        async def send_downstream(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        async def wrapped_send(message: Message) -> None:
            nonlocal capture_envelope, response_body_size, held_start, held_body
            if message["type"] == "http.response.start":
                response_info["status_code"] = message.get("status")
                headers = Headers(raw=message.get("headers", []))
                media_type = headers.get("content-type", "").split(";", 1)[0].lower()
                is_json = media_type == "application/json" or media_type.endswith(
                    "+json"
                )
                is_file = "content-disposition" in headers or "accept-ranges" in headers
                capture_envelope = not is_file and (is_json or not media_type)
                if (
                    not is_file
                    and media_type != "text/event-stream"
                    and _should_hold_response(scope, message, headers, is_json)
                ):
                    held_start = message
                    return
            elif message["type"] == "http.response.body":
                if capture_envelope and (body := message.get("body", b"")):
                    response_body_size += len(body)
                    if response_body_size <= _MAX_RESPONSE_ENVELOPE_BYTES:
                        response_body_parts.append(body)
                    else:
                        capture_envelope = False
                        response_body_parts.clear()
                if not message.get("more_body", False):
                    if response_body_parts:
                        _capture_response_envelope(
                            b"".join(response_body_parts), response_info
                        )
                    if held_start is not None:
                        held_body = message
                        return
            if held_start is not None:
                # A streamed chunk or ASGI extension must follow its start.
                await send_downstream(held_start)
                held_start = None
            await send_downstream(message)

        async def write_log(
            error_response: JSONResponse | None = None, *, wait: bool = False
        ) -> None:
            try:
                if error_response is not None:
                    response_info["status_code"] = error_response.status_code
                    _capture_response_envelope(error_response.body, response_info)
                await self._write_log(
                    scope=scope,
                    request_info=request_info,
                    response_info=response_info,
                    duration_ms=int((time.time() - start_time) * 1000),
                    wait=wait,
                )
            except Exception as exc:
                get_logger(__name__).warning(
                    "Operation audit preparation failed trace_id={} error_type={}",
                    _request_trace_id(scope),
                    type(exc).__name__,
                )

        deferred = False
        audit_attempted = False
        try:
            await self.app(scope, wrapped_receive, wrapped_send)
        except (Exception, asyncio.CancelledError) as exc:
            if held_start is not None:
                # The client has not seen the prepared success. Request-scope
                # cleanup may have rolled back the underlying business write.
                response_info.update(
                    status_code=None, response_code=None, response_message=None
                )
            # 中文: 响应开始前的 500 由外层 Starlette 异常处理器发送。
            # EN: The outer Starlette handler sends a 500 before response start.
            if (
                self.defer_server_errors
                and not response_started
                and not isinstance(exc, asyncio.CancelledError)
            ):
                scope[_DEFERRED_SERVER_ERROR_AUDIT] = write_log
                deferred = True
            raise
        else:
            if held_body is not None:
                audit_attempted = True
                audit = asyncio.create_task(write_log(wait=True))
                try:
                    done, _ = await asyncio.wait((audit,), timeout=_AUDIT_WAIT_TIMEOUT)
                    if not done:
                        get_logger(__name__).warning(
                            "Operation audit wait expired trace_id={}",
                            _request_trace_id(scope),
                        )
                    elif not audit.cancelled():
                        await audit
                finally:
                    if not audit.done():
                        audit.cancel()
            if held_start is not None:
                await send_downstream(held_start)
            if held_body is not None:
                await send_downstream(held_body)
        finally:
            if not deferred and not audit_attempted:
                await write_log()

    async def _collect_request_info(
        self, scope: Scope, receive: Receive
    ) -> dict[str, Any]:
        """
        收集请求信息 / Collect request info

        Args:
            scope: ASGI scope
            receive: ASGI receive

        Returns:
            请求信息字典 / Request info dict
        """
        headers = Headers(scope=scope)

        # 基础信息 / Basic info
        info: dict[str, Any] = {
            "method": scope.get("method", ""),
            "path": scope.get("path", ""),
            "query_string": ""
            if scope.get("path", "").startswith("/api/public/login-provider/")
            else scope.get("query_string", b"").decode("utf-8", errors="ignore"),
            "ip": get_client_ip(scope),
            "user_agent": headers.get("user-agent"),
        }

        # 解析查询参数 / Parse query params
        if info["query_string"]:
            from urllib.parse import parse_qs

            info["query_params"] = sanitize_mapping(parse_qs(info["query_string"]))
        else:
            info["query_params"] = None

        # 收集请求体（仅对 POST/PUT/PATCH） / Collect request body (POST/PUT/PATCH only)
        body_parts: list[bytes] = []
        if info["method"] in ("POST", "PUT", "PATCH"):
            body = b""
            while True:
                message = await receive()
                chunk = message.get("body", b"")
                if chunk:
                    body += chunk
                    body_parts.append(chunk)
                if not message.get("more_body"):
                    break

            # 解析并脱敏请求体 / Parse and sanitize request body
            if body:
                try:
                    content_type = headers.get("content-type", "")
                    if "application/json" in content_type:
                        body_data = json.loads(body)
                        if info["path"].rstrip("/") in _DOMAIN_PROOF_UPLOAD_PATHS:
                            info["request_body"] = _domain_proof_audit_metadata(
                                body_data
                            )
                        else:
                            info["request_body"] = sanitize_body(body_data)
                    else:
                        # 非 JSON 请求体，仅记录大小 / Non-JSON body, record size only
                        info["request_body"] = {
                            "_size": len(body),
                            "_type": content_type,
                        }
                except (json.JSONDecodeError, UnicodeDecodeError):
                    info["request_body"] = {
                        "_size": len(body),
                        "_error": "parse_failed",
                    }

        info["_body_parts"] = body_parts
        return info

    async def _get_user_info(self, scope: Scope) -> dict[str, Any]:
        """
        从 scope 获取用户信息 / Get user info from scope

        优先从 PermissionMiddleware 注入的 state 获取，
        否则尝试从 Token 解析。
        Prefers state injected by PermissionMiddleware,
        otherwise parses from Token.
        """
        headers = Headers(scope=scope)
        auth_header = headers.get("authorization", "")

        user_info = {
            "tenant_id": None,
            "user_type": UserTypeEnum.ANONYMOUS.value,
            "user_id": None,
            "username": None,
            "nickname": None,
            "ai_proxy": None,
        }

        if not auth_header.startswith("Bearer "):
            return user_info

        token = auth_header[7:]

        # Get full token payload / 获取完整的 token payload
        payload = await get_token_payload(token, TOKEN_TYPE_ACCESS)
        if payload is None:
            return user_info

        token_scope = payload.get("scope")
        user_id = payload.get("sub")
        tenant_id = payload.get("tenant_id")
        impersonated_by = payload.get(
            "impersonated_by"
        )  # Impersonation flag / 一键登录标记

        if not user_id:
            return user_info

        # AI proxy request: keep the real user identity, but record AI actor
        # info so audit logs distinguish agent-driven operations.
        # AI 代理请求：保留真实用户身份，同时记录 AI 操作者信息以便审计区分。
        if payload.get("actor") == "ai_agent":
            ai_proxy = payload.get("ai_proxy")
            if isinstance(ai_proxy, dict):
                user_info["ai_proxy"] = ai_proxy

        # Admin impersonating tenant case / 平台管理员一键登录企业的情况：
        # token scope is tenant_admin, but has impersonated_by flag
        # Should be recorded as platform admin's operation / 记录为平台管理员的操作
        if impersonated_by is not None:
            user_info["user_type"] = UserTypeEnum.ADMIN.value
            user_info["user_id"] = int(
                impersonated_by
            )  # Use real platform admin ID / 使用真实的平台管理员 ID
            user_info["tenant_id"] = (
                None  # Platform logs not associated with tenant / 平台端日志不关联企业
            )
            return user_info

        # Determine user type by scope / 根据 scope 判断用户类型
        if token_scope == TOKEN_SCOPE_ADMIN:
            user_info["user_type"] = UserTypeEnum.ADMIN.value
            user_info["user_id"] = int(user_id)
        elif token_scope == TOKEN_SCOPE_TENANT_ADMIN:
            user_info["user_type"] = UserTypeEnum.TENANT_ADMIN.value
            user_info["user_id"] = int(user_id)
            user_info["tenant_id"] = tenant_id
        elif token_scope == TOKEN_SCOPE_TENANT_USER:
            user_info["user_type"] = UserTypeEnum.TENANT_USER.value
            user_info["user_id"] = int(user_id)
            user_info["tenant_id"] = tenant_id

        return user_info

    async def _write_log(
        self,
        scope: Scope,
        request_info: dict[str, Any],
        response_info: dict[str, Any],
        duration_ms: int,
        wait: bool = False,
    ) -> None:
        """
        Write log asynchronously / 异步写入日志

        Args:
            scope: ASGI scope
            request_info: Request info / 请求信息
            response_info: Response info / 响应信息
            duration_ms: Request duration / 请求耗时
        """
        from app.services.system.operation_log_service import create_log_async

        if wait:
            user_info = await asyncio.wait_for(
                self._get_user_info(scope), timeout=_AUDIT_IDENTITY_TIMEOUT
            )
        else:
            user_info = await self._get_user_info(scope)

        # Get username and nickname / 获取用户名和昵称
        username = user_info.get("username")
        nickname = user_info.get("nickname")

        # Get trace_id from scope state (injected by TraceIdMiddleware)
        # 从 scope state 获取 trace_id（由 TraceIdMiddleware 注入）
        state = Request(scope).state
        trace_id = _request_trace_id(scope)

        # If user_id exists, prefer from scope state (injected by PermissionMiddleware) / 优先从 scope state 获取
        if user_info.get("user_id"):
            user = getattr(state, "user", None)
            state_user_id = getattr(user, "id", None) if user else None
            state_tenant_id = getattr(user, "tenant_id", None) if user else None
            expected_tenant_id = user_info.get("tenant_id")
            same_actor = bool(
                user
                and state_user_id == user_info.get("user_id")
                and (
                    (expected_tenant_id is None and state_tenant_id in {None, 0})
                    or state_tenant_id == expected_tenant_id
                )
            )
            if same_actor:
                if not username and hasattr(user, "username"):
                    username = user.username
                if not nickname and hasattr(user, "nickname"):
                    nickname = user.nickname

        # Extract permission info from route (module, action, resource) / 从路由提取权限信息
        path = request_info.get("path", "")
        method = request_info.get("method", "")
        module, action, resource = extract_permission_from_route(scope)

        # Check special action types (e.g. login, logout) / 检查特殊操作类型
        special_action = get_special_action(path)
        if special_action:
            action = special_action
            # Rebuild resource for special actions / 特殊操作重新构建 resource
            if module:
                resource = f"{module}:{action}"

        # If action not found, use HTTP method mapping as fallback / 未获取到 action 时使用 HTTP 方法映射
        if not action:
            action = METHOD_ACTION_MAP.get(method, "other")

        # AI proxy operations carry actor info in identity_snapshot
        # AI 代理操作在 identity_snapshot 中携带操作者信息
        identity_snapshot = None
        ai_proxy = user_info.get("ai_proxy")
        if isinstance(ai_proxy, dict):
            identity_snapshot = {"actor": "ai_agent", **ai_proxy}

        # Async write / 异步写入
        task = create_log_async(
            trace_id=trace_id,
            tenant_id=user_info.get("tenant_id"),
            user_type=user_info.get("user_type", UserTypeEnum.ANONYMOUS.value),
            user_id=user_info.get("user_id"),
            username=username,
            nickname=nickname,
            module=module,
            action=action,
            resource=resource,
            method=method,
            path=path,
            query_params=request_info.get("query_params"),
            request_body=request_info.get("request_body"),
            status_code=response_info.get("status_code"),
            response_code=response_info.get("response_code"),
            response_message=response_info.get("response_message"),
            ip=request_info.get("ip"),
            user_agent=request_info.get("user_agent"),
            duration_ms=duration_ms,
            identity_snapshot=identity_snapshot,
        )
        if wait and task is not None:
            await task


__all__ = ["AuditLogMiddleware", "complete_server_error_audit"]
