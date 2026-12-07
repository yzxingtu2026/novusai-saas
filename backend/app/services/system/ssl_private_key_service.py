"""Authorize and audit application and operator-approved ingress key disclosure."""

from datetime import datetime, timezone
from typing import Literal

from cryptography import x509
from cryptography.fernet import InvalidToken
from fastapi import Request
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.domain_edge_https import (
    get_edge_https_public_certificate,
    is_edge_https_managed,
)
from app.core.domains import normalize_hostname
from app.core.edge_private_keys import get_matching_projected_key, has_projected_key
from app.core.i18n import _
from app.core.public_certificates import parse_public_chain
from app.core.redis import cache_increment
from app.core.security import (
    TOKEN_SCOPE_ADMIN,
    TOKEN_SCOPE_TENANT_ADMIN,
    get_token_payload,
    normalize_positive_subject_id,
    verify_password,
)
from app.enums import ErrorCode
from app.enums.domain import SslCertStatus
from app.exceptions import BusinessException, NotFoundException, RateLimitException
from app.middleware.trace import extract_optional_trace_id
from app.models import Admin, TenantAdmin
from app.models.tenant.domain_ssl_certificate import DomainSslCertificate
from app.models.tenant.tenant_domain import TenantDomain
from app.rbac.services.permission_service import PermissionService
from app.services.system.operation_log_service import OperationLogService
from app.services.system.ssl_certificate_service import SslCertificateService
from app.services.system.tenant_domain_service import TenantDomainService

SSL_PRIVATE_KEY_PERMISSION = "tenant_domain:ssl_export_private_key"
_ATTEMPTS = 5
_WINDOW_SECONDS = 600
Actor = Admin | TenantAdmin
Surface = Literal["admin", "tenant"]


def _has_dedicated_leaf(
    domain: TenantDomain, certificate: DomainSslCertificate | None
) -> bool:
    if (
        not certificate
        or certificate.domain_id != domain.id
        or certificate.tenant_id != domain.tenant_id
        or certificate.status != SslCertStatus.ACTIVE.value
        or not certificate.private_key_encrypted
    ):
        return False
    chain = parse_public_chain(certificate.certificate or "")
    if not chain:
        return False
    leaf = chain[0]
    try:
        san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        return (
            len(san.value) == 1
            and isinstance(san.value[0], x509.DNSName)
            and normalize_hostname(san.value[0].value)
            == normalize_hostname(domain.domain)
            and leaf.not_valid_before_utc
            <= datetime.now(timezone.utc)
            < leaf.not_valid_after_utc
        )
    except (x509.ExtensionNotFound, x509.DuplicateExtension, ValueError):
        return False


class SslPrivateKeyService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.certificates = SslCertificateService(db)
        self.domains = TenantDomainService(db)

    async def _can_access(
        self, request: Request, surface: Surface, actor: Actor, domain: TenantDomain
    ) -> bool:
        if is_edge_https_managed(
            domain.domain
        ) or await self.domains._is_default_domain(domain):
            return False
        return await self._has_direct_session(request, surface, actor, domain)

    async def _has_direct_session(
        self, request: Request, surface: Surface, actor: Actor, domain: TenantDomain
    ) -> bool:
        if (
            request.url.scheme != "https"
            or not domain.is_verified
            or (surface == "admin" and not getattr(actor, "is_super", False))
            or (
                surface == "tenant"
                and (
                    not getattr(actor, "is_owner", False)
                    or actor.tenant_id != domain.tenant_id
                )
            )
        ):
            return False
        kind, _, token = request.headers.get("authorization", "").partition(" ")
        scope = TOKEN_SCOPE_ADMIN if surface == "admin" else TOKEN_SCOPE_TENANT_ADMIN
        claims = (
            await get_token_payload(token)
            if kind.lower() == "bearer" and token
            else None
        )
        if (
            not claims
            or claims.get("scope") != scope
            or normalize_positive_subject_id(claims.get("sub")) != actor.id
            or "impersonated_by" in claims
            or "impersonate_role_id" in claims
            or not isinstance(claims.get("jti"), str)
            or not claims["jti"]
        ):
            return False
        if surface == "tenant":
            if (
                normalize_positive_subject_id(claims.get("tenant_id"))
                != domain.tenant_id
            ):
                return False
            permissions = PermissionService(self.db)
            granted = await permissions.get_tenant_admin_permissions(actor)
            return (
                SSL_PRIVATE_KEY_PERMISSION in granted
                and "tenant_domain:ssl_detail" in granted
            )
        return True

    async def can_export(
        self,
        request: Request,
        surface: Surface,
        actor: Actor,
        domain: TenantDomain,
        certificate: DomainSslCertificate,
    ) -> bool:
        if not _has_dedicated_leaf(domain, certificate) or not await self._can_access(
            request, surface, actor, domain
        ):
            return False
        try:
            await self.domains.ensure_custom_domain_entitled(domain.tenant_id, domain)
        except BusinessException:
            return False
        return True

    async def _managed_certificate(
        self, domain: TenantDomain
    ) -> tuple[str, str] | None:
        if not domain.is_verified:
            return None
        edge, pem = get_edge_https_public_certificate(
            domain.domain, default_domain=await self.domains._is_default_domain(domain)
        )
        if (
            edge
            and pem
            and edge["status"] in {"active", "expiring"}
            and (fingerprint := edge["fingerprint_sha256"])
        ):
            return fingerprint, pem
        return None

    async def managed_key_fingerprint(
        self, request: Request, actor: Admin, domain: TenantDomain, public_pem: str
    ) -> str | None:
        """Expose capability for the same ingress leaf shown in the drawer."""
        if not settings.DOMAIN_EDGE_HTTPS_PRIVATE_KEY_DIR:
            return None
        observed = await self._managed_certificate(domain)
        if not observed or observed[1] != public_pem:
            return None
        if not await self._has_direct_session(request, "admin", actor, domain):
            return None
        return observed[0] if has_projected_key(observed[0]) else None

    async def _verify_current_password(
        self, surface: Surface, actor: Actor, password: str
    ) -> None:
        try:
            count = await cache_increment(
                f"auth:ssl-key-export:{surface}:{actor.id}", ttl=_WINDOW_SECONDS
            )
        except RedisError:
            raise BusinessException(
                message=_("ssl_certificate.private_key_unavailable"),
                code=ErrorCode.SERVICE_UNAVAILABLE,
                status_code=503,
            ) from None
        if count > _ATTEMPTS:
            raise RateLimitException(message=_("auth.rate_limited"))
        try:
            valid = (
                bool(password)
                and len(password.encode("utf-8")) <= 72
                and await run_in_threadpool(
                    verify_password, password, actor.password_hash
                )
            )
        except (ValueError, TypeError):
            valid = False
        if not valid:
            raise BusinessException(
                message=_("ssl_certificate.private_key_password_invalid"),
                code=ErrorCode.FORBIDDEN,
                status_code=403,
            )

    async def reveal(
        self,
        request: Request,
        surface: Surface,
        actor: Actor,
        domain: TenantDomain,
        certificate_id: int,
        password: str,
    ) -> str:
        if not await self._can_access(request, surface, actor, domain):
            raise BusinessException(
                message=_("ssl_certificate.private_key_forbidden"),
                code=ErrorCode.FORBIDDEN,
                status_code=403,
            )
        await self._verify_current_password(surface, actor, password)
        domain_id, tenant_id = domain.id, domain.tenant_id
        locked = await self.certificates._lock_domain(domain_id)
        await self.certificates.ensure_domain_ssl_entitled(domain_id, tenant_id)
        await self.domains.ensure_application_ssl_domain(locked)
        current = await self.certificates.get_cert_detail(domain_id)
        if (
            not current
            or current.id != certificate_id
            or not _has_dedicated_leaf(locked, current)
        ):
            raise NotFoundException(
                message=_("ssl_certificate.private_key_unavailable")
            )
        try:
            key = self.certificates._decrypt_private_key(
                current.private_key_encrypted,
                await self.certificates._get_encryption_key(),
            )
            self.certificates._validate_certificate(current.certificate, key)
        except (BusinessException, InvalidToken, ValueError):
            raise NotFoundException(
                message=_("ssl_certificate.private_key_unavailable")
            ) from None
        await self._audit(
            request, surface, actor, locked, {"certificate_id": certificate_id}
        )
        return key

    async def reveal_managed(
        self,
        request: Request,
        actor: Admin,
        domain: TenantDomain,
        fingerprint: str,
        password: str,
    ) -> str:
        if not await self._has_direct_session(request, "admin", actor, domain):
            raise BusinessException(
                message=_("ssl_certificate.private_key_forbidden"),
                code=ErrorCode.FORBIDDEN,
                status_code=403,
            )
        if not settings.DOMAIN_EDGE_HTTPS_PRIVATE_KEY_DIR:
            raise NotFoundException(
                message=_("ssl_certificate.private_key_unavailable")
            )
        await self._verify_current_password("admin", actor, password)
        domain_id, tenant_id = domain.id, domain.tenant_id
        locked = await self.certificates._lock_domain(domain_id)
        observed = await self._managed_certificate(locked)
        if not observed or locked.tenant_id != tenant_id or observed[0] != fingerprint:
            raise NotFoundException(
                message=_("ssl_certificate.private_key_unavailable")
            )
        key = get_matching_projected_key(fingerprint, observed[1])
        if not key:
            raise NotFoundException(
                message=_("ssl_certificate.private_key_unavailable")
            )
        await self._audit(
            request, "admin", actor, locked, {"fingerprint_sha256": fingerprint}
        )
        return key

    async def _audit(
        self,
        request: Request,
        surface: Surface,
        actor: Actor,
        domain: TenantDomain,
        certificate_ref: dict[str, int | str],
    ) -> None:
        await OperationLogService(self.db).create_log(
            tenant_id=domain.tenant_id if surface == "tenant" else None,
            user_type="tenant_admin" if surface == "tenant" else "admin",
            user_id=actor.id,
            username=actor.username,
            module="tenant_domain",
            action="ssl_private_key_accessed",
            resource=SSL_PRIVATE_KEY_PERMISSION,
            method="POST",
            path=request.url.path,
            request_body={
                "tenant_id": domain.tenant_id,
                "domain_id": domain.id,
                **certificate_ref,
            },
            status_code=200,
            response_code=0,
            trace_id=extract_optional_trace_id(
                getattr(request.state, "trace_id", None)
            ),
        )
        await self.db.commit()
