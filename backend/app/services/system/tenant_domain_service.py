"""
企业域名服务 / Tenant Domain Service

提供企业域名的业务逻辑（平台级，非企业隔离）
Provides tenant domain business logic (platform-level, no tenant isolation).
"""

import secrets

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.configs.service import ConfigService
from app.core.base_model import utc_now
from app.core.base_service import GlobalService, TenantService
from app.core.config import settings
from app.core.cors import (
    forget_verified_custom_domain,
    remember_verified_custom_domain,
)
from app.core.domain_edge_https import is_edge_https_managed
from app.core.domains import normalize_hostname, normalize_tenant_suffix
from app.core.hosts_helper import (
    async_add_host_entry,
    async_get_domain_entry_status,
    async_get_runtime_info,
    async_remove_host_entry,
    is_dev_local,
)
from app.core.i18n import _
from app.enums import ErrorCode
from app.enums.domain import DomainSslStatus
from app.exceptions import BusinessException, NotFoundException
from app.models.tenant.tenant import Tenant
from app.models.tenant.tenant_domain import TenantDomain
from app.repositories.system.tenant_domain_repository import (
    DomainPrimaryAdmissionError,
    TenantDomainRepository,
)
from app.repositories.tenant.tenant_domain_tenant_repository import (
    TenantDomainTenantRepository,
)

_CONFIG_KEY_VERIFICATION_PREFIX = "domain_verification_prefix"


class TenantDomainService(GlobalService[TenantDomain, TenantDomainRepository]):
    """
    企业域名服务 / Tenant domain service.

    提供域名特有的业务方法
    注意：域名管理是平台级操作，不做企业隔离
    """

    model = TenantDomain
    repository_class = TenantDomainRepository

    async def _get_domain_suffix(self) -> str:
        """Use the deployed routing suffix, never a mutable database override."""
        suffix = settings.TENANT_DOMAIN_SUFFIX
        return normalize_tenant_suffix(suffix) if suffix else ""

    async def _get_verification_prefix(self) -> str:
        """
        获取域名验证 DNS 前缀 / Get domain verification DNS prefix.

        优先从平台配置读取，回退到环境变量
        """
        config_service = ConfigService(self.db)
        prefix = await config_service.get_platform_config(
            _CONFIG_KEY_VERIFICATION_PREFIX,
            default=settings.DOMAIN_VERIFICATION_PREFIX,
        )
        return prefix or settings.DOMAIN_VERIFICATION_PREFIX

    async def _get_tenant_with_plan(self, tenant_id: int) -> Tenant | None:
        """
        获取企业及其套餐信息 / Get tenant with plan.
        """
        result = await self.db.execute(
            select(Tenant)
            .where(Tenant.id == tenant_id, Tenant.is_deleted.is_(False))
            .options(selectinload(Tenant.tenant_plan))
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def _check_custom_domain_allowed(self, tenant_id: int) -> tuple[bool, int]:
        """
        检查企业是否允许添加自定义域名 / Check if tenant can add custom domain.

        Args:
            tenant_id: 企业 ID

        Returns:
            (is_allowed, max_custom_domains) 元组
        """
        tenant = await self._get_tenant_with_plan(tenant_id)
        if not tenant:
            return False, 0

        from app.services.tenant.quota_service import QuotaService

        quota_check = await QuotaService(self.db, tenant).check_domain_quota()
        if not quota_check.allowed:
            return False, 0

        return True, quota_check.limit

    async def _is_default_domain(self, domain_obj: TenantDomain) -> bool:
        suffix = await self._get_domain_suffix()
        if not suffix:
            return False
        host = normalize_hostname(domain_obj.domain)
        label = host.removesuffix(suffix)
        return host.endswith(suffix) and bool(label) and "." not in label

    @staticmethod
    def _reject_edge_managed_ssl(domain: TenantDomain) -> None:
        if is_edge_https_managed(domain.domain):
            raise BusinessException(
                message=_("ssl_certificate.edge_managed"),
                code=ErrorCode.CONFLICT,
                status_code=409,
            )

    async def ensure_application_ssl_domain(self, domain: TenantDomain) -> None:
        """Reject per-domain mutations for deployment-owned HTTPS."""
        if await self._is_default_domain(domain):
            raise BusinessException(
                message=_("ssl_certificate.managed_wildcard"),
                code=ErrorCode.CONFLICT,
                status_code=409,
            )
        self._reject_edge_managed_ssl(domain)

    async def _create_unique_domain(self, data: dict) -> TenantDomain:
        """Translate a competing registration without aborting the outer request."""
        try:
            async with self.db.begin_nested():
                return await self.create(data)
        except IntegrityError as exc:
            if await self.repo.domain_exists(data["domain"]):
                raise BusinessException(
                    message=_("tenant_domain.already_exists"),
                    code=ErrorCode.DUPLICATE_ENTRY,
                ) from exc
            raise

    async def ensure_custom_domain_entitled(
        self,
        tenant_id: int,
        domain_obj: TenantDomain,
    ) -> None:
        """
        Ensure custom-domain activation operations are still allowed by the plan.

        Default tenant subdomains remain usable for cleanup and fallback flows. Custom
        domains require an active plan with custom-domain entitlement at the moment an
        operation activates, extends, or promotes them.
        """
        if getattr(domain_obj, "tenant_id", tenant_id) != tenant_id:
            raise BusinessException(
                message=_("tenant_domain.not_found"), code=ErrorCode.FORBIDDEN
            )
        tenant = await self._get_tenant_with_plan(tenant_id)
        if not tenant:
            raise BusinessException(
                message=_("tenant_domain.custom_domain_disabled"),
                code=ErrorCode.FORBIDDEN,
            )
        if await self._is_default_domain(domain_obj):
            suffix = await self._get_domain_suffix()
            if normalize_hostname(domain_obj.domain) != normalize_hostname(
                f"{tenant.code}{suffix}"
            ):
                raise BusinessException(
                    message=_("tenant_domain.not_found"), code=ErrorCode.FORBIDDEN
                )
            return

        from app.services.tenant.quota_service import QuotaService

        quota_check = await QuotaService(self.db, tenant).check_domain_quota(
            additional=0
        )
        if not quota_check.allowed:
            raise BusinessException(
                message=quota_check.message
                or _("tenant_domain.custom_domain_disabled"),
                code=ErrorCode.FORBIDDEN,
            )

    async def create_default_domain(
        self,
        tenant_id: int,
        tenant_code: str,
    ) -> TenantDomain | None:
        """
        创建企业默认域名 / Create tenant default domain.

        默认域名格式: {tenant_code}{suffix}
        后缀从平台配置读取（tenant_domain_suffix）
        自动标记为主域名、已验证

        Args:
            tenant_id: 企业 ID
            tenant_code: 企业编码

        Returns:
            创建的默认域名；未配置后缀时返回 None / The default domain, if a suffix is configured.
        """
        suffix = await self._get_domain_suffix()
        if not suffix:
            return None
        try:
            label = normalize_hostname(tenant_code)
            if "." in label or ":" in label or "." in tenant_code:
                raise ValueError("Tenant code must be a single DNS label")
            domain = normalize_hostname(f"{label}{suffix}")
        except ValueError as exc:
            raise BusinessException(
                message=_("tenant_domain.invalid_format"),
                code=ErrorCode.VALIDATION_ERROR,
            ) from exc

        tenant = await self._get_tenant_with_plan(tenant_id)
        if not tenant or normalize_hostname(tenant.code) != label:
            raise BusinessException(
                message=_("tenant_domain.not_found"), code=ErrorCode.FORBIDDEN
            )

        await self.repo.release_deleted_domain(domain)
        if await self.repo.domain_exists(domain):
            raise BusinessException(
                message=_("tenant_domain.already_exists"),
                code=ErrorCode.DUPLICATE_ENTRY,
            )

        data = {
            "tenant_id": tenant_id,
            "domain": domain,
            "is_verified": True,
            "verified_at": utc_now(),
            "is_primary": True,
            "ssl_status": DomainSslStatus.ACTIVE.value,
            "remark": _("tenant_domain.default_domain_remark"),
        }

        result = await self._create_unique_domain(data)

        # ⚠️  LOCAL DEV ENVIRONMENT: auto-inject default domain into hosts file / 本地开发自动写 hosts / local dev hosts inject
        if self._should_inject_hosts() and is_dev_local():
            await async_add_host_entry(domain)

        return result

    async def add_custom_domain(
        self,
        tenant_id: int,
        domain: str,
        remark: str | None = None,
    ) -> TenantDomain:
        """
        添加自定义域名 / Add custom domain.

        自定义域名需要 DNS 验证后才能使用

        Args:
            tenant_id: 企业 ID
            domain: 域名
            remark: 备注

        Returns:
            创建的域名

        Raises:
            BusinessException: 域名已存在、配额超限或套餐不允许自定义域名
        """
        from app.schemas.tenant.domain import TenantDomainCreateRequest

        # Share validation with the transport so direct service callers cannot
        # bypass canonicalization or register the platform's managed namespace.
        try:
            domain = TenantDomainCreateRequest(domain=domain).domain
        except ValueError as exc:
            raise BusinessException(
                message=_("tenant_domain.invalid_format"),
                code=ErrorCode.VALIDATION_ERROR,
            ) from exc

        is_allowed, max_domains = await self._check_custom_domain_allowed(tenant_id)
        if not is_allowed:
            raise BusinessException(
                message=_("tenant_domain.custom_domain_disabled"),
                code=ErrorCode.FORBIDDEN,
            )

        domains = await self.repo.get_tenant_domains(tenant_id)
        custom_count = 0
        for existing in domains:
            if not await self._is_default_domain(existing):
                custom_count += 1

        if max_domains > 0 and custom_count >= max_domains:
            raise BusinessException(
                message=_("tenant_domain.quota_exceeded"),
                code=ErrorCode.DOMAIN_QUOTA_EXCEEDED,
            )

        await self.repo.release_deleted_domain(domain)
        if await self.repo.domain_exists(domain):
            raise BusinessException(
                message=_("tenant_domain.already_exists"),
                code=ErrorCode.DUPLICATE_ENTRY,
            )

        verification_token = self._generate_verification_token()

        data = {
            "tenant_id": tenant_id,
            "domain": domain,
            "is_verified": False,
            "is_primary": False,
            "ssl_status": DomainSslStatus.PENDING.value,
            "verification_token": verification_token,
            "remark": remark,
        }

        return await self._create_unique_domain(data)

    async def _get_domain_target_for_update(
        self,
        tenant_id: int,
        domain_id: int,
    ) -> TenantDomain:
        """Reuse primary admission without completing the caller's transaction."""
        try:
            domain = await self.repo.get_primary_target_for_update(tenant_id, domain_id)
        except DomainPrimaryAdmissionError as exc:
            raise BusinessException(
                message=_(f"tenant_domain.primary_switch_{exc.reason}"),
                code=ErrorCode.CONFLICT,
                data={"reason": f"domain_primary_{exc.reason}"},
            ) from None
        if not domain:
            raise NotFoundException(message=_("tenant_domain.not_found"))
        return domain

    async def remove_domain(self, domain_id: int) -> bool:
        """
        删除域名 / Delete domain.

        Args:
            domain_id: 域名 ID

        Returns:
            是否删除成功

        Raises:
            NotFoundException: 域名不存在
            BusinessException: 不能删除主域名或默认域名
        """
        domain_obj = await self.get_by_id(domain_id)
        if not domain_obj:
            raise NotFoundException(
                message=_("tenant_domain.not_found"),
            )

        domain_obj = await self._get_domain_target_for_update(
            domain_obj.tenant_id, domain_id
        )

        if await self._is_default_domain(domain_obj):
            raise BusinessException(
                message=_("tenant_domain.cannot_delete_default"),
                code=ErrorCode.FORBIDDEN,
            )

        if domain_obj.is_primary:
            raise BusinessException(
                message=_("tenant_domain.cannot_delete_primary"),
                code=ErrorCode.FORBIDDEN,
            )

        domain_str = domain_obj.domain
        deleted = await self.delete(domain_id)
        if deleted:
            await self.repo.release_deleted_domain(domain_str)
            forget_verified_custom_domain(domain_str)

        # ⚠️  LOCAL DEV ENVIRONMENT: remove deleted custom domain from hosts file / 本地开发移除 hosts / local dev hosts remove
        if deleted and self._should_inject_hosts() and is_dev_local():
            await async_remove_host_entry(domain_str)

        return deleted

    async def set_primary_domain(
        self,
        tenant_id: int,
        domain_id: int,
    ) -> TenantDomain:
        """
        设置主域名 / Set primary domain.

        每个企业只能有一个主域名

        Args:
            tenant_id: 企业 ID
            domain_id: 域名 ID

        Returns:
            设置后的域名

        Raises:
            NotFoundException: 域名不存在
            BusinessException: 域名不属于该企业或未验证
        """
        domain = await self.get_by_id(domain_id)
        if not domain:
            raise NotFoundException(
                message=_("tenant_domain.not_found"),
            )

        if domain.tenant_id != tenant_id:
            raise BusinessException(
                message=_("tenant_domain.not_found"),
                code=ErrorCode.FORBIDDEN,
            )

        domain = await self._get_domain_target_for_update(tenant_id, domain_id)

        if not domain.is_verified:
            raise BusinessException(
                message=_("tenant_domain.not_verified"),
                code=ErrorCode.VALIDATION_ERROR,
            )

        await self.ensure_custom_domain_entitled(tenant_id, domain)
        await self.repo.clear_primary_flag(tenant_id)

        result = await self.update(domain_id, {"is_primary": True})
        if not result:
            raise NotFoundException(message=_("tenant_domain.not_found"))
        return result

    def _should_auto_provision_after_verify(self) -> bool:
        """
        域名验证成功后是否自动触发签发 / Whether to auto-start certificate issuance after domain verification.

        管理端本地 DEBUG 环境默认不自动签发；
        Tenant-side service overrides this to keep real issuance behavior.
        """
        return not settings.DEBUG

    def _send_ssl_provision_task(
        self, domain_id: int, *, expected_certificate_id: int | None = None
    ) -> None:
        """发送 SSL 签发任务 / Enqueue SSL provisioning task."""
        from app.celery_app import celery_app

        replacement = (
            {"kwargs": {"expected_certificate_id": expected_certificate_id}}
            if expected_certificate_id is not None
            else {}
        )
        celery_app.send_task(
            "app.tasks.ssl_tasks.task_provision_ssl",
            args=[domain_id],
            queue="default",
            countdown=2,
            **replacement,
        )

    async def _get_current_ssl_certificate(self, domain_id: int):
        from app.services.system.ssl_certificate_service import SslCertificateService

        return await SslCertificateService(self.db).get_cert_detail(domain_id)

    async def trigger_ssl_provision(
        self,
        domain_id: int,
        *,
        force_replace: bool = False,
        require_auto_renew: bool = False,
    ) -> dict:
        """Prepare, commit, then dispatch; shared HTTPS creates no domain job."""
        from app.core.managed_https import get_managed_https
        from app.enums.domain import SslCertStatus

        domain = await self.get_by_id(domain_id)
        if not domain:
            raise NotFoundException(message=_("tenant_domain.not_found"))
        await self.ensure_custom_domain_entitled(domain.tenant_id, domain)
        expected_certificate_id = None
        managed = await self._is_default_domain(domain)
        if not managed:
            self._reject_edge_managed_ssl(domain)
        if force_replace and not managed:
            current = await self._get_current_ssl_certificate(domain_id)
            if not current or current.status not in {
                SslCertStatus.ACTIVE.value,
                SslCertStatus.EXPIRED.value,
            }:
                raise BusinessException(
                    message=_("ssl_certificate.cert_not_current"),
                    code=ErrorCode.CONFLICT,
                    status_code=409,
                )
            expected_certificate_id = current.id
        domain = await self.start_ssl_provision(
            domain_id,
            expected_certificate_id=expected_certificate_id,
            require_auto_renew=require_auto_renew,
        )
        if managed:
            return {
                "status": "managed_wildcard",
                "managed_https": get_managed_https(domain.domain),
            }
        await self.db.commit()
        await self.dispatch_ssl_provision(
            domain_id, expected_certificate_id=expected_certificate_id
        )
        return {"status": DomainSslStatus.PROVISIONING.value}

    async def trigger_ssl_renew(self, domain_id: int) -> None:
        """Renew only the current recoverable platform-issued domain certificate."""
        from app.enums.domain import SslCertStatus, SslCertType
        from app.services.system.dns_provider import ensure_dns_provider_ready

        domain = await self.get_by_id(domain_id)
        if not domain:
            raise NotFoundException(message=_("tenant_domain.not_found"))
        await self.ensure_custom_domain_entitled(domain.tenant_id, domain)
        if not domain.is_verified:
            raise BusinessException(
                message=_("ssl_certificate.domain_not_verified"),
                code=ErrorCode.VALIDATION_ERROR,
            )
        await self.ensure_application_ssl_domain(domain)
        cert = await self._get_current_ssl_certificate(domain_id)
        if (
            not cert
            or cert.cert_type != SslCertType.PLATFORM.value
            or cert.status
            not in {SslCertStatus.ACTIVE.value, SslCertStatus.EXPIRED.value}
        ):
            raise BusinessException(
                message=_("ssl_certificate.cert_not_current"),
                code=ErrorCode.CONFLICT,
                status_code=409,
            )
        await ensure_dns_provider_ready(self.db)
        from app.celery_app import celery_app

        celery_app.send_task(
            "app.tasks.ssl_tasks.task_renew_ssl",
            kwargs={"cert_id": cert.id},
            queue="default",
        )

    async def start_ssl_provision(
        self,
        domain_id: int,
        *,
        expected_certificate_id: int | None = None,
        require_auto_renew: bool = False,
    ) -> TenantDomain:
        """
        校验 DNS 自动化能力并触发签发 / Validate DNS automation readiness and enqueue provisioning.
        """
        from app.enums.domain import SslCertStatus
        from app.services.system.dns_provider import ensure_dns_provider_ready

        domain = await self.get_by_id(domain_id)
        if not domain:
            raise NotFoundException(message=_("tenant_domain.not_found"))
        if not domain.is_verified:
            raise BusinessException(
                message=_("ssl_certificate.domain_not_verified"),
                code=ErrorCode.VALIDATION_ERROR,
            )
        # The deployed wildcard serves managed tenant subdomains. Per-domain ACME
        # issuance would require needless DNS challenges for every new tenant.
        if await self._is_default_domain(domain):
            await self.ensure_custom_domain_entitled(domain.tenant_id, domain)
            return domain
        self._reject_edge_managed_ssl(domain)
        if domain.ssl_status == DomainSslStatus.PROVISIONING.value:
            raise BusinessException(
                message=_("ssl_certificate.provision_in_progress"),
                code=ErrorCode.CONFLICT,
                status_code=409,
            )

        await self.ensure_custom_domain_entitled(domain.tenant_id, domain)
        current = await self._get_current_ssl_certificate(domain_id)
        recoverable = current and current.status in {
            SslCertStatus.ACTIVE.value,
            SslCertStatus.EXPIRED.value,
        }
        if expected_certificate_id is not None:
            if not recoverable or current.id != expected_certificate_id:
                raise BusinessException(
                    message=_("ssl_certificate.cert_not_current"),
                    code=ErrorCode.CONFLICT,
                    status_code=409,
                )
        elif recoverable:
            raise BusinessException(
                message=_("ssl_certificate.replace_required"),
                code=ErrorCode.CONFLICT,
                status_code=409,
            )
        await ensure_dns_provider_ready(self.db)
        if require_auto_renew:
            from app.services.system.ssl_renewal_readiness_service import (
                ensure_ssl_renewal_schedule_ready,
            )

            await ensure_ssl_renewal_schedule_ready(self.db)
        result = await self.update(
            domain_id,
            {"ssl_status": DomainSslStatus.PROVISIONING.value},
        )
        if not result:
            raise NotFoundException(message=_("tenant_domain.not_found"))

        return result

    async def dispatch_ssl_provision(
        self, domain_id: int, *, expected_certificate_id: int | None = None
    ) -> None:
        """Dispatch only after the caller has committed the provisioning state."""
        domain = await self.get_by_id(domain_id)
        if (
            not domain
            or await self._is_default_domain(domain)
            or is_edge_https_managed(domain.domain)
        ):
            return
        if domain.ssl_status != DomainSslStatus.PROVISIONING.value:
            return
        try:
            if expected_certificate_id is None:
                self._send_ssl_provision_task(domain_id)
            else:
                self._send_ssl_provision_task(
                    domain_id, expected_certificate_id=expected_certificate_id
                )
        except Exception:
            from app.services.system.ssl_certificate_service import (
                SslCertificateService,
            )

            await SslCertificateService(self.db).mark_provision_failed(
                domain_id, "SSL task dispatch failed"
            )
            await self.db.commit()
            raise

    async def maybe_auto_start_ssl_after_verify(
        self,
        domain: TenantDomain,
    ) -> TenantDomain | None:
        """
        在验证事务提交后再决定是否自动触发签发 / Decide whether to auto-start provisioning after verify transaction has committed.
        """
        if not self._should_auto_provision_after_verify() or is_edge_https_managed(
            domain.domain
        ):
            return None

        from app.services.system.dns_provider import audit_dns_provider_config

        readiness = await audit_dns_provider_config(self.db)
        if not readiness["ready"]:
            return None

        return await self.start_ssl_provision(domain.id)

    async def verify_domain(self, domain_id: int) -> TenantDomain:
        """
        验证域名 / Verify domain.

        查询 DNS TXT 记录验证域名所有权

        Args:
            domain_id: 域名 ID

        Returns:
            验证后的域名

        Raises:
            NotFoundException: 域名不存在
            BusinessException: 域名已验证或验证失败
        """
        domain = await self.get_by_id(domain_id)
        if not domain:
            raise NotFoundException(
                message=_("tenant_domain.not_found"),
            )

        if domain.is_verified:
            raise BusinessException(
                message=_("tenant_domain.already_verified"),
                code=ErrorCode.VALIDATION_ERROR,
            )

        await self.ensure_custom_domain_entitled(domain.tenant_id, domain)

        expected_identity = (
            domain.tenant_id,
            normalize_hostname(domain.domain),
            domain.verification_token,
        )

        # 开发模式跳过 DNS 验证
        if settings.DEBUG:
            is_valid = True
        else:
            is_valid = await self._verify_dns_txt_record(domain)

        if not is_valid:
            raise BusinessException(
                message=_("tenant_domain.verify_failed"),
                code=ErrorCode.VALIDATION_ERROR,
            )

        domain = await self._admit_domain_verification(domain_id, expected_identity)
        result = await self.update(
            domain_id,
            {
                "is_verified": True,
                "verified_at": utc_now(),
                "ssl_status": DomainSslStatus.NONE.value,
            },
        )
        if not result:
            raise NotFoundException(message=_("tenant_domain.not_found"))

        # ⚠️  LOCAL DEV ENVIRONMENT: auto-inject verified custom domain into hosts file / 本地开发自动写 hosts / local dev hosts inject
        if self._should_inject_hosts() and is_dev_local():
            await async_add_host_entry(domain.domain)
        remember_verified_custom_domain(domain.domain)

        return result

    async def _admit_domain_verification(
        self,
        domain_id: int,
        expected_identity: tuple[int, str, str | None],
    ) -> TenantDomain:
        """中文: 写入前将 DNS 证明绑定到锁定的当前域名。

        EN: Bind completed DNS proof to the locked live domain before writing it.
        """
        # 中文: DNS 查询不持锁，标量身份不会被 ORM 刷新覆盖。
        # EN: DNS runs before locking; scalar proof identity survives ORM refresh.
        domain = await self._get_domain_target_for_update(
            expected_identity[0], domain_id
        )
        if (
            domain.tenant_id,
            normalize_hostname(domain.domain),
            domain.verification_token,
        ) != expected_identity:
            raise BusinessException(
                message=_("tenant_domain.verify_failed"),
                code=ErrorCode.VALIDATION_ERROR,
            )
        if domain.is_verified:
            raise BusinessException(
                message=_("tenant_domain.already_verified"),
                code=ErrorCode.VALIDATION_ERROR,
            )
        await self.ensure_custom_domain_entitled(expected_identity[0], domain)
        return domain

    async def _verify_dns_txt_record(self, domain: TenantDomain) -> bool:
        """
        验证 DNS TXT 记录 / Verify DNS TXT record.

        Args:
            domain: 域名实例

        Returns:
            验证是否通过
        """
        import asyncio

        import dns.resolver

        prefix = await self._get_verification_prefix()

        txt_record_name = f"{prefix}.{domain.domain}"
        expected_value = domain.verification_token
        if not expected_value:
            return False

        try:
            answers = await asyncio.to_thread(
                dns.resolver.resolve, txt_record_name, "TXT", lifetime=5.0
            )

            for rdata in answers:
                txt_value = b"".join(rdata.strings)
                if txt_value == expected_value.encode("utf-8"):
                    return True

            return False

        except dns.exception.DNSException:
            return False

    async def get_tenant_domains(self, tenant_id: int) -> list[TenantDomain]:
        """
        获取企业所有域名 / Get all tenant domains.

        Args:
            tenant_id: 企业 ID

        Returns:
            域名列表，主域名排在前面
        """
        return await self.repo.get_tenant_domains(tenant_id)

    async def get_primary_domain(self, tenant_id: int) -> TenantDomain | None:
        """
        获取企业主域名 / Get tenant primary domain.

        Args:
            tenant_id: 企业 ID

        Returns:
            主域名或 None
        """
        return await self.repo.get_primary_domain(tenant_id)

    async def get_by_domain(self, domain: str) -> TenantDomain | None:
        """
        根据域名获取记录 / Get record by domain.

        Args:
            domain: 域名

        Returns:
            域名实例或 None
        """
        return await self.repo.get_by_domain(normalize_hostname(domain))

    async def update_domain(
        self,
        domain_id: int,
        remark: str | None = None,
    ) -> TenantDomain:
        """
        更新域名信息 / Update domain info.

        Args:
            domain_id: 域名 ID
            remark: 备注

        Returns:
            更新后的域名

        Raises:
            NotFoundException: 域名不存在
        """
        domain = await self.get_by_id(domain_id)
        if not domain:
            raise NotFoundException(
                message=_("tenant_domain.not_found"),
            )

        data = {}
        if remark is not None:
            data["remark"] = remark

        if not data:
            return domain

        result = await self.update(domain_id, data)
        if not result:
            raise NotFoundException(message=_("tenant_domain.not_found"))
        return result

    def _generate_verification_token(self) -> str:
        """
        生成域名验证 Token / Generate domain verification token.

        Returns:
            32 位随机字符串
        """
        return secrets.token_hex(16)

    async def get_cname_target(self, tenant_id: int) -> str | None:
        """
        获取企业的 CNAME 解析目标 / Get tenant CNAME target.

        Args:
            tenant_id: 企业 ID

        Returns:
            CNAME 目标（如 tenant_code.novusai.com）
        """
        suffix = await self._get_domain_suffix()
        if not suffix:
            return None
        tenant = await self._get_tenant_with_plan(tenant_id)
        return f"{tenant.code}{suffix}" if tenant else None

    async def get_verification_record(self, domain_obj: TenantDomain) -> dict:
        """
        获取 DNS 验证记录信息 / Get DNS verification record info.

        Args:
            domain_obj: 域名实例

        Returns:
            验证记录信息
        """
        prefix = await self._get_verification_prefix()
        return {
            "type": "TXT",
            "name": f"{prefix}.{domain_obj.domain}",
            "value": domain_obj.verification_token,
        }

    async def _get_owned_domain(self, tenant_id: int, domain_id: int) -> TenantDomain:
        """获取指定企业拥有的域名，不存在则抛错 / Get a domain owned by the specified tenant, or raise when not found"""
        domain = await self.get_by_id(domain_id)
        if not domain or domain.tenant_id != tenant_id:
            raise NotFoundException(message=_("tenant_domain.not_found"))
        return domain

    def _build_dev_host_domain_status(
        self, domain_obj: TenantDomain, runtime: dict, entry_status: dict
    ) -> dict:
        """构建单个域名的 Dev Hosts 状态响应 / Build the Dev Hosts status response for a single domain"""
        eligible = bool(domain_obj.is_verified)
        if not eligible:
            return {
                "domain_id": domain_obj.id,
                "domain": domain_obj.domain,
                "eligible": False,
                "status": "not_required",
                "managed": False,
                "matched_ip": None,
                "reason": "unverified",
            }

        reason = None
        if entry_status["status"] == "unsupported":
            reason = "unsupported_platform"
        elif not runtime["enabled"]:
            reason = "dev_hosts_disabled"
        elif runtime["requires_elevation"] and entry_status["status"] == "missing":
            reason = "requires_elevation"

        return {
            "domain_id": domain_obj.id,
            "domain": domain_obj.domain,
            "eligible": True,
            "status": entry_status["status"],
            "managed": entry_status["managed"],
            "matched_ip": entry_status["matched_ip"],
            "reason": reason,
        }

    async def get_dev_hosts_status(self, tenant_id: int) -> dict:
        """获取企业全部域名的 Dev Hosts 状态 / Get Dev Hosts status for all domains of the tenant"""
        runtime = await async_get_runtime_info()
        domains = await self.repo.get_tenant_domains(tenant_id)

        domain_statuses = []
        for domain_obj in domains:
            entry_status = await async_get_domain_entry_status(domain_obj.domain)
            domain_statuses.append(
                self._build_dev_host_domain_status(domain_obj, runtime, entry_status)
            )

        return {
            "runtime": runtime,
            "domains": domain_statuses,
        }

    async def sync_dev_host(self, tenant_id: int, domain_id: int) -> dict:
        """同步单个域名到 Dev Hosts / Sync a single domain into Dev Hosts"""
        domain = await self._get_owned_domain(tenant_id, domain_id)
        if not domain.is_verified:
            raise BusinessException(
                message=_("tenant_domain.not_verified"),
                code=ErrorCode.VALIDATION_ERROR,
            )

        if self._should_inject_hosts():
            await async_add_host_entry(domain.domain)

        runtime = await async_get_runtime_info()
        entry_status = await async_get_domain_entry_status(domain.domain)
        return {
            "runtime": runtime,
            "domain": self._build_dev_host_domain_status(domain, runtime, entry_status),
        }

    async def remove_dev_host(self, tenant_id: int, domain_id: int) -> dict:
        """移除单个域名的托管 Dev Hosts 条目 / Remove the managed Dev Hosts entry for a single domain"""
        domain = await self._get_owned_domain(tenant_id, domain_id)

        if self._should_inject_hosts():
            await async_remove_host_entry(domain.domain)

        runtime = await async_get_runtime_info()
        entry_status = await async_get_domain_entry_status(domain.domain)
        return {
            "runtime": runtime,
            "domain": self._build_dev_host_domain_status(domain, runtime, entry_status),
        }

    async def sync_all_dev_hosts(self, tenant_id: int) -> dict:
        """批量同步企业全部可写入的 Dev Hosts 条目 / Batch sync all eligible Dev Hosts entries for the tenant"""
        domains = await self.repo.get_tenant_domains(tenant_id)
        synced = 0
        skipped = 0

        if self._should_inject_hosts():
            for domain_obj in domains:
                if not domain_obj.is_verified:
                    skipped += 1
                    continue
                if await async_add_host_entry(domain_obj.domain):
                    synced += 1
                else:
                    skipped += 1
        else:
            skipped = len(domains)

        overview = await self.get_dev_hosts_status(tenant_id)
        overview["synced"] = synced
        overview["skipped"] = skipped
        return overview

    def _should_inject_hosts(self) -> bool:
        """
        是否允许在当前服务上下文中注入 hosts / Whether hosts injection is allowed in current context.

        管理端（TenantDomainService）返回 True；
        企业端（TenantDomainTenantService）覆盖返回 False，防止误写入。
        """
        return True

    def get_cname_record(self, domain: TenantDomain) -> dict:
        """
        获取 CNAME 记录信息 / Get CNAME record info.

        Args:
            domain: 域名实例

        Returns:
            CNAME 记录信息
        """
        return {
            "type": "CNAME",
            "name": domain.domain,
            "value": domain.cname_target,
        }

    async def batch_provision_ssl(self, tenant_id: int) -> int:
        """
        批量为企业所有已验证但无 SSL 的域名触发签发 / Batch trigger SSL issuance for verified domains without SSL.

        Args:
            tenant_id: 企业 ID

        Returns:
            触发签发的域名数量
        """
        from app.enums.domain import DomainSslStatus, SslCertStatus
        from app.services.system.dns_provider import ensure_dns_provider_ready

        domains = await self.repo.get_ssl_provision_candidates(tenant_id)
        custom_domains = []
        self._ssl_batch_skipped = 0
        for domain in domains:
            if await self._is_default_domain(domain) or is_edge_https_managed(
                domain.domain
            ):
                self._ssl_batch_skipped += 1
                continue
            await self.ensure_custom_domain_entitled(tenant_id, domain)
            current = await self._get_current_ssl_certificate(domain.id)
            if current and current.status in {
                SslCertStatus.ACTIVE.value,
                SslCertStatus.EXPIRED.value,
            }:
                self._ssl_batch_skipped += 1
                continue
            custom_domains.append(domain)
        if not custom_domains:
            self._pending_ssl_domain_ids = []
            return 0
        await ensure_dns_provider_ready(self.db)

        triggered = 0
        self._pending_ssl_domain_ids = []
        for domain in custom_domains:
            result = await self.update(
                domain.id,
                {"ssl_status": DomainSslStatus.PROVISIONING.value},
            )
            if not result:
                self._ssl_batch_skipped += 1
                continue
            self._pending_ssl_domain_ids.append(domain.id)
            triggered += 1

        return triggered

    @property
    def ssl_batch_skipped(self) -> int:
        """Candidates skipped by the most recent batch preparation."""
        return self._ssl_batch_skipped

    async def dispatch_batch_ssl_provision(self) -> None:
        """Dispatch this service instance's batch after the caller commits it."""
        failure = None
        for domain_id in self._pending_ssl_domain_ids:
            try:
                await self.dispatch_ssl_provision(domain_id)
            except Exception as exc:
                failure = exc
        if failure is not None:
            raise failure


class TenantDomainTenantService(
    TenantDomainService, TenantService[TenantDomain, TenantDomainTenantRepository]
):
    model = TenantDomain
    repository_class = TenantDomainTenantRepository

    def __init__(self, db, tenant_id: int):
        TenantService.__init__(self, db, tenant_id)

    def _should_inject_hosts(self) -> bool:
        """企业端禁止 hosts 注入，防止非预期写入本地系统文件 / Tenant side: disable hosts injection."""
        return False

    def _should_auto_provision_after_verify(self) -> bool:
        """企业端始终尝试自动签发 / Tenant side always attempts auto provisioning when DNS automation is ready."""
        return True

    async def set_primary_domain(
        self,
        tenant_id: int,
        domain_id: int,
    ) -> TenantDomain:
        domain = await self.get_by_id(domain_id)
        if not domain or domain.tenant_id != tenant_id:
            raise NotFoundException(message=_("tenant_domain.not_found"))
        return await super().set_primary_domain(tenant_id, domain_id)

    async def start_ssl_provision(
        self,
        domain_id: int,
        *,
        expected_certificate_id: int | None = None,
        require_auto_renew: bool = False,
    ) -> TenantDomain:
        domain = await self.get_by_id(domain_id)
        if not domain or domain.tenant_id != self.tenant_id:
            raise NotFoundException(message=_("tenant_domain.not_found"))
        await self.ensure_custom_domain_entitled(self.tenant_id, domain)
        return await super().start_ssl_provision(
            domain_id,
            expected_certificate_id=expected_certificate_id,
            require_auto_renew=require_auto_renew,
        )

    async def verify_domain(self, domain_id: int) -> TenantDomain:
        """
        企业端域名验证 — 永远执行真实 DNS 验证，不受 DEBUG 模式影响 / Tenant domain verification: always real DNS, DEBUG does not bypass.

        安全原则：企业端不应因 DEBUG=true 而绕过 DNS 验证。
        """
        domain = await self.get_by_id(domain_id)
        if not domain:
            raise NotFoundException(
                message=_("tenant_domain.not_found"),
            )

        if domain.is_verified:
            raise BusinessException(
                message=_("tenant_domain.already_verified"),
                code=ErrorCode.VALIDATION_ERROR,
            )

        await self.ensure_custom_domain_entitled(self.tenant_id, domain)

        expected_identity = (
            domain.tenant_id,
            normalize_hostname(domain.domain),
            domain.verification_token,
        )

        # 企业端始终执行真实 DNS 验证，不跳过
        is_valid = await self._verify_dns_txt_record(domain)

        if not is_valid:
            raise BusinessException(
                message=_("tenant_domain.verify_failed"),
                code=ErrorCode.VALIDATION_ERROR,
            )

        domain = await self._admit_domain_verification(domain_id, expected_identity)
        result = await self.update(
            domain_id,
            {
                "is_verified": True,
                "verified_at": utc_now(),
                "ssl_status": DomainSslStatus.NONE.value,
            },
        )
        if not result:
            raise NotFoundException(message=_("tenant_domain.not_found"))

        remember_verified_custom_domain(domain.domain)
        return result


__all__ = ["TenantDomainService", "TenantDomainTenantService"]
