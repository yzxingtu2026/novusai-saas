"""
Plugin Socket.IO auth wrapper. / 插件 Socket.IO 鉴权包装器。

Provides unified JWT authentication, tenant isolation, and connection rate limiting
for plugin-registered Socket.IO namespaces. Wraps plugin-custom AsyncNamespace
via proxy pattern, injecting auth logic before on_connect.
/ 为插件注册的 Socket.IO namespace 提供统一的 JWT 认证、企业隔离、连接限流能力。
"""

from __future__ import annotations

import contextlib
import uuid
from typing import Any

import socketio
from socketio.exceptions import ConnectionRefusedError as SocketConnectionRefusedError

from app.core.logging import LogManager
from app.core.response import build_error_event, build_exception_debug
from app.core.security import (
    REFRESH_TOKEN_FAMILY_CLAIM,
    TENANT_ADMIN_SESSION_EPOCH_CLAIM,
    TENANT_SESSION_EPOCH_CLAIM,
    TOKEN_SCOPE_ADMIN,
    TOKEN_SCOPE_TENANT_ADMIN,
    TOKEN_SCOPE_TENANT_USER,
    TOKEN_TYPE_ACCESS,
    TokenExpiredError,
    decode_token,
    normalize_positive_subject_id,
    tenant_admin_session_epoch_matches,
    tenant_session_epoch_matches,
)
from app.middleware.trace import (
    extract_optional_trace_id,
    normalize_trace_id,
    trace_id_var,
)
from app.sio.error_utils import socket_connect_refusal
from app.sio.socket_trace import (
    register_tenant_socket_session,
    socket_token_is_current,
    tenant_socket_session_is_current,
    unregister_tenant_socket_session,
)
from app.sio.tenant_boundary import socket_matches_authenticated_tenant

logger = LogManager.get_logger("plugin.sio")

# Scope constant mapping (consistent with app.core.security)
# / scope 常量映射
_TOKEN_SCOPES = (TOKEN_SCOPE_ADMIN, TOKEN_SCOPE_TENANT_ADMIN, TOKEN_SCOPE_TENANT_USER)


def _extract_trace_id(payload: dict[str, Any] | None = None) -> str | None:
    """Extract a safe trace id from plugin Socket.IO payload / 从插件 Socket.IO 载荷提取安全 trace id。"""
    if not isinstance(payload, dict):
        return None
    return extract_optional_trace_id(payload.get("trace_id"))


class PluginAuthNamespaceWrapper(socketio.AsyncNamespace):
    """
    Plugin Socket.IO namespace auth proxy.
    / 插件 Socket.IO namespace 鉴权代理

    Wraps plugin-custom AsyncNamespace subclass, injecting JWT validation +
    scope check + tenant isolation + connection rate limiting before on_connect.
    / 包装插件自定义的 AsyncNamespace 子类，注入鉴权逻辑。

    After auth passes, session_data (user_id, user_type, tenant_id) is saved
    to SIO session; plugin handler can access via get_session(sid).
    / 鉴权通过后保存 session_data 到 SIO session。

    All non connect/disconnect events are delegated directly to plugin handler.
    / 所有非 connect/disconnect 事件直接委托给插件 handler。
    """

    def __init__(
        self,
        delegate: socketio.AsyncNamespace,
        plugin_name: str,
        auth_scopes: list[str] | None = None,
    ) -> None:
        # Use delegate's namespace path / 使用 delegate 的 namespace 路径
        super().__init__(delegate.namespace)
        self._delegate = delegate
        self._plugin_name = plugin_name
        self._auth_scopes = auth_scopes or ["tenant_admin"]
        # Point delegate's server reference to self (set by server after registration)
        # / 将 delegate 的 server 引用指向自身
        self._delegate_event_handlers: dict[str, Any] = {}
        # sid → session backup (instance-level, avoid cross-plugin sid key conflicts)
        # / sid → session 备份
        self._sid_sessions: dict[str, dict] = {}

    def _set_server(self, server: Any) -> None:
        """Server registration callback — sync set delegate's server
        / server 注册回调"""
        super()._set_server(server)
        if hasattr(self._delegate, "_set_server"):
            self._delegate._set_server(server)

    async def on_connect(
        self, sid: str, environ: dict, auth: dict | None = None
    ) -> None:
        """
        Connection authentication.
        / 连接鉴权

        1. Check WS master switch / 检查 WS 总开关
        2. Extract and verify JWT token + scope / 提取并验证 JWT
        3. Connection rate limiting / 连接频率限制
        4. Per-user max connection limit / 单用户最大连接数限制
        5. Query user info (confirm exists and active) / 查询用户信息
        6. Save session, join rooms / 保存 session，加入 rooms
        7. Delegate to plugin handler's on_connect (if any) / 委托给插件 handler
        """
        trace_id = normalize_trace_id(
            _extract_trace_id(auth), default=str(uuid.uuid4())
        )
        trace_id_var.set(trace_id)
        session_data = None
        connected = False
        try:
            # 1. WS master switch / WS 总开关
            from app.sio.ws_config import get_ws_configs

            ws_cfg = await get_ws_configs("ws_enabled", "ws_max_connections_per_user")
            if not ws_cfg.get("ws_enabled", True):
                raise socket_connect_refusal("websocket_disabled")

            # 2. JWT authentication / JWT 认证
            if not auth or not auth.get("token"):
                raise socket_connect_refusal("token_required")

            token = str(auth["token"]).removeprefix("Bearer ").strip()
            if not token:
                raise socket_connect_refusal("token_required")

            try:
                payload = await decode_token(token, raise_on_expired=True)
            except TokenExpiredError as exc:
                raise socket_connect_refusal("token_expired") from exc
            if payload is None or payload.get("type") != TOKEN_TYPE_ACCESS:
                raise socket_connect_refusal("authentication_failed")
            matched_scope = payload.get("scope")
            user_id = normalize_positive_subject_id(payload.get("sub"))
            if (
                user_id is None
                or matched_scope not in _TOKEN_SCOPES
                or matched_scope not in self._auth_scopes
            ):
                raise socket_connect_refusal("authentication_failed")

            # 3. Connection rate limiting / 连接频率限制
            from app.sio.presence import check_connect_rate

            rate_key = f"plugin_{self._plugin_name}_{matched_scope}"
            if not await check_connect_rate(rate_key, user_id):
                raise socket_connect_refusal("rate_limited")

            # 4. Per-user max connection limit / 单用户最大连接数限制
            from app.sio.presence import PresenceManager

            # 5. Query user + tenant_id / 查询用户
            tenant_id = None
            session_epoch = None
            employee_epoch = None

            from sqlalchemy import select

            from app.core.database import async_session_factory
            from app.models import Admin, Tenant, TenantAdmin, TenantUser

            async with async_session_factory() as db:
                if matched_scope == TOKEN_SCOPE_ADMIN:
                    result = await db.execute(
                        select(Admin).where(
                            Admin.id == user_id,
                            Admin.is_deleted.is_(False),
                            Admin.is_active.is_(True),
                        )
                    )
                    admin = result.scalar_one_or_none()
                    if not admin:
                        raise socket_connect_refusal("account_not_found")
                    username = admin.username

                else:
                    identity_model = (
                        TenantAdmin
                        if matched_scope == TOKEN_SCOPE_TENANT_ADMIN
                        else TenantUser
                    )
                    result = await db.execute(
                        select(identity_model, Tenant.session_revocation_epoch)
                        .join(Tenant, Tenant.id == identity_model.tenant_id)
                        .where(
                            identity_model.id == user_id,
                            identity_model.is_deleted.is_(False),
                            identity_model.is_active.is_(True),
                            Tenant.is_active.is_(True),
                            Tenant.is_deleted.is_(False),
                        )
                    )
                    row = result.one_or_none()
                    if row is None:
                        raise socket_connect_refusal("account_not_found")
                    identity, session_epoch = row
                    tenant_id = identity.tenant_id
                    username = identity.username
                    if normalize_positive_subject_id(
                        payload.get("tenant_id")
                    ) != tenant_id or not tenant_session_epoch_matches(
                        payload, session_epoch
                    ):
                        raise socket_connect_refusal("authentication_failed")
                    if matched_scope == TOKEN_SCOPE_TENANT_ADMIN:
                        employee_epoch = identity.session_revocation_epoch
                        if not tenant_admin_session_epoch_matches(
                            payload, employee_epoch
                        ):
                            raise socket_connect_refusal("authentication_failed")

            if tenant_id is not None and not await socket_matches_authenticated_tenant(
                environ, tenant_id
            ):
                raise socket_connect_refusal("authentication_failed")

            max_conn = int(ws_cfg.get("ws_max_connections_per_user", 5))
            current_conn = await PresenceManager.get_user_connection_count(
                rate_key, user_id, tenant_id
            )
            if current_conn >= max_conn:
                raise socket_connect_refusal("max_connections_exceeded")

            # 6. Save session / 保存 session
            session_data = {
                "user_id": user_id,
                "user_type": matched_scope,
                "tenant_id": tenant_id,
                "username": username,
                "plugin_name": self._plugin_name,
                "trace_id": trace_id,
                TENANT_SESSION_EPOCH_CLAIM: session_epoch,
                "token_jti": payload.get("jti"),
                "token_exp": payload.get("exp"),
                REFRESH_TOKEN_FAMILY_CLAIM: payload.get(REFRESH_TOKEN_FAMILY_CLAIM),
            }
            if employee_epoch is not None:
                session_data[TENANT_ADMIN_SESSION_EPOCH_CLAIM] = employee_epoch
            await self.save_session(sid, session_data)
            self._sid_sessions[sid] = session_data
            if tenant_id is not None:
                await register_tenant_socket_session(
                    tenant_id, self.namespace, sid, session_epoch
                )
                if not await tenant_socket_session_is_current(session_data):
                    raise socket_connect_refusal("authentication_failed")

            # Join standard rooms / 加入标准 rooms
            await self.enter_room(sid, f"user:{user_id}")
            if tenant_id:
                await self.enter_room(sid, f"tenant:{tenant_id}")

            # Online status / 在线状态
            await PresenceManager.set_online(rate_key, user_id, tenant_id)
            session_data["presence_online"] = True

            logger.info(
                "Plugin SIO {} connected: sid={} user_id={} scope={} tenant_id={}",
                self.namespace,
                sid,
                user_id,
                matched_scope,
                tenant_id,
            )

            # 7. Delegate to plugin handler's on_connect (if any)
            # / 委托给插件 handler
            if hasattr(self._delegate, "on_connect"):
                await self._delegate.on_connect(sid, environ, auth)
            connected = True
        except SocketConnectionRefusedError:
            raise
        except Exception as exc:
            logger.error(
                "Plugin SIO {} connect failed: sid={} error={}",
                self.namespace,
                sid,
                exc,
                exc_info=True,
            )
            raise socket_connect_refusal("connection_failed", exc=exc) from exc
        finally:
            if not connected and session_data is not None:
                self._sid_sessions.pop(sid, None)
                if tenant_id is not None:
                    with contextlib.suppress(Exception):
                        await unregister_tenant_socket_session(
                            tenant_id, self.namespace, sid, session_epoch
                        )
                if session_data.pop("presence_online", False):
                    with contextlib.suppress(Exception):
                        await PresenceManager.set_offline(rate_key, user_id, tenant_id)
            trace_id_var.set("")

    async def on_disconnect(self, sid: str, reason: str = "") -> None:
        """Disconnect, clean up online status, delegate to plugin handler
        / 断开连接，清理在线状态，委托给插件 handler"""
        session = self._sid_sessions.pop(sid, None)
        if not session:
            with contextlib.suppress(Exception):
                session = await self.get_session(sid)
        trace_id_var.set(
            normalize_trace_id(
                (session or {}).get("trace_id"), default=str(uuid.uuid4())
            )
        )
        try:
            if session:
                user_id = session.get("user_id")
                tenant_id = session.get("tenant_id")
                matched_scope = session.get("user_type", "")
                rate_key = f"plugin_{self._plugin_name}_{matched_scope}"

                if tenant_id is not None:
                    with contextlib.suppress(Exception):
                        await unregister_tenant_socket_session(
                            tenant_id,
                            self.namespace,
                            sid,
                            session[TENANT_SESSION_EPOCH_CLAIM],
                        )

                if user_id and session.pop("presence_online", False):
                    try:
                        from app.sio.presence import PresenceManager

                        await PresenceManager.set_offline(
                            rate_key,
                            user_id,
                            tenant_id,
                        )
                    except Exception as exc:
                        logger.warning(
                            "Plugin SIO {} presence cleanup failed: {}",
                            self.namespace,
                            exc,
                        )

            logger.info(
                "Plugin SIO {} disconnected: sid={} reason={}",
                self.namespace,
                sid,
                reason,
            )

            # Delegate to plugin handler's on_disconnect (if any)
            # / 委托给插件 handler
            if hasattr(self._delegate, "on_disconnect"):
                await self._delegate.on_disconnect(sid, reason)
        finally:
            trace_id_var.set("")

    async def trigger_event(self, event: str, *args: Any) -> Any:
        """
        Event dispatch — delegate non connect/disconnect events to plugin handler.
        / 事件分发 — 非 connect/disconnect 事件委托给插件 handler。

        python-socketio's AsyncNamespace calls trigger_event when receiving events.
        Override this method to route custom events to plugin delegate.
        / 覆盖此方法，将自定义事件路由到插件 delegate。
        """
        # connect/disconnect already handled by this class
        # / connect/disconnect 已由本类处理
        if event in ("connect", "disconnect"):
            return await super().trigger_event(event, *args)

        sid = str(args[0]) if args else ""
        payload = args[1] if len(args) > 1 and isinstance(args[1], dict) else None
        session = self._sid_sessions.get(sid)
        if session is None and sid:
            with contextlib.suppress(Exception):
                session = await self.get_session(sid)

        trace_id = normalize_trace_id(
            _extract_trace_id(payload)
            or (session or {}).get("trace_id")
            or str(uuid.uuid4())
        )
        trace_id_var.set(trace_id)
        if session is not None and session.get("trace_id") != trace_id:
            session = {**session, "trace_id": trace_id}
            with contextlib.suppress(Exception):
                await self.save_session(sid, session)
            self._sid_sessions[sid] = session
        try:
            if session is None:
                return None
            is_current = (
                socket_token_is_current
                if session.get("user_type") == TOKEN_SCOPE_ADMIN
                else tenant_socket_session_is_current
            )
            if not await is_current(session):
                if sid:
                    await self.disconnect(sid)
                return None
            # Delegate to plugin handler (compatible with async/sync)
            # / 委托给插件 handler
            handler = getattr(self._delegate, f"on_{event}", None)
            if handler:
                import asyncio

                if asyncio.iscoroutinefunction(handler):
                    return await handler(*args)
                return handler(*args)

            # No matching handler — ignore / 无匹配 handler
            return None
        except Exception as exc:
            logger.error(
                "Plugin SIO {} event failed: event={} sid={} error={}",
                self.namespace,
                event,
                sid,
                exc,
                exc_info=True,
            )
            return build_error_event(
                code="PLUGIN_SOCKET_EVENT_ERROR",
                message="Internal server error",
                trace_id=trace_id_var.get() or None,
                debug=build_exception_debug(exc),
                extra={"event": event},
            )
        finally:
            trace_id_var.set("")


__all__ = ["PluginAuthNamespaceWrapper"]
