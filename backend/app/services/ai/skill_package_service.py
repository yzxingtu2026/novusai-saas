"""
技能包 Service / Skill Package Service
"""

from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction

from app.core.base_service import GlobalService, TenantService
from app.core.i18n import _
from app.core.logging import LogManager
from app.exceptions import BusinessException, NotFoundException
from app.models.ai.skill_package import SkillPackage
from app.repositories.ai.skill_package_repository import (
    AdminSkillPackageRepository,
    SkillPackageRepository,
)
from app.schemas.common.query import QuerySpec
from app.schemas.common.select import SelectResponse
from app.services.ai.retired_skill_guard import (
    ensure_not_retired_online_search_package,
)

logger = LogManager.get_logger("ai")
_STORAGE_CLEANUP_KEY = "pending_skill_package_storage_cleanup"


def _clean_committed_storage(session: Session) -> None:
    transaction = session.get_nested_transaction() or session.get_transaction()
    pending = session.info[_STORAGE_CLEANUP_KEY]
    package_ids = pending.pop(transaction, set())
    if transaction is not None and transaction.parent is not None:
        pending.setdefault(transaction.parent, set()).update(package_ids)
        return
    if not package_ids:
        return

    from app.ai.skills.packaging import cleanup_skill_storage

    for package_id in package_ids:
        try:
            cleanup_skill_storage(package_id)
        except (OSError, ValueError) as exc:
            logger.error(
                "Committed skill package storage cleanup failed: package_id={} error_type={}",
                package_id,
                type(exc).__name__,
            )


def _discard_ended_transaction(
    session: Session, transaction: SessionTransaction
) -> None:
    session.info[_STORAGE_CLEANUP_KEY].pop(transaction, None)


def _schedule_storage_cleanup(db: AsyncSession, package_id: int) -> None:
    """Retain package files until the root transaction commits its row deletion."""
    session = db.sync_session
    transaction = session.get_nested_transaction() or session.get_transaction()
    if transaction is None:
        raise RuntimeError("Skill package storage cleanup requires an open transaction")
    if _STORAGE_CLEANUP_KEY not in session.info:
        session.info[_STORAGE_CLEANUP_KEY] = {}
        event.listen(session, "after_commit", _clean_committed_storage)
        event.listen(session, "after_transaction_end", _discard_ended_transaction)
    pending = session.info[_STORAGE_CLEANUP_KEY]
    pending.setdefault(transaction, set()).add(package_id)


def _ensure_not_retired_online_search_package(data: dict[str, Any]) -> None:
    ensure_not_retired_online_search_package(data)


async def _build_resolved_tools_payload(
    db,
    pkg: SkillPackage,
    skills,
) -> dict[str, Any]:
    """Build catalog-resolution preview payload.

    This endpoint previews package contents without AgentSkillGrant context; it is
    not the runtime truth for a specific agent turn.
    """
    from app.ai.skills.resolver import SkillResolver

    resolver = SkillResolver(db=db)
    resolve_result = await resolver.resolve(skills)
    issues = [
        issue.to_dict() if hasattr(issue, "to_dict") else dict(issue or {})
        for issue in list(getattr(resolve_result, "resolution_issues", []) or [])
    ]

    if resolve_result.warnings:
        logger.warning(
            "Resolved tools for package {} with {} warnings: {}",
            pkg.id,
            len(resolve_result.warnings),
            "; ".join(resolve_result.warnings),
        )

    tools = [
        {
            "name": td.name,
            "description": td.description,
            "tool_type": td.tool_type,
            "parameters": [
                {
                    "name": p.name,
                    "type": p.type,
                    "description": p.description,
                    "required": p.required,
                }
                for p in (td.parameters or [])
            ],
            "source_skill_id": td.source_skill_id,
            "source_skill_name": td.source_skill_name,
            "source_plugin": td.source_plugin or pkg.source_plugin,
        }
        for td in resolve_result.tools
    ]
    if issues and not tools:
        resolution_status = "unavailable"
    elif issues:
        resolution_status = "degraded"
    elif not tools:
        resolution_status = "empty"
    else:
        resolution_status = "available"

    return {
        "package_id": pkg.id,
        "package_name": pkg.name,
        "source_plugin": pkg.source_plugin,
        "preview_mode": "catalog_resolution",
        "runtime_truth": False,
        "resolution_status": resolution_status,
        "resolution_issues": issues,
        "resolution_issue_count": len(issues),
        "tool_count": len(tools),
        "tools": tools,
    }


class SkillPackageService(TenantService[SkillPackage, SkillPackageRepository]):
    """
    企业端技能包 Service / Tenant skill package service.

    企业 HTTP 仅暴露只读目录（列表/详情/技能/解析工具）；写操作由管理端或其它内部路径负责。
    """

    model = SkillPackage
    repository_class = SkillPackageRepository

    async def _before_create(self, data: dict[str, Any]) -> None:
        """创建前校验：名称唯一性 / Before create: name uniqueness."""
        await super()._before_create(data)
        _ensure_not_retired_online_search_package(data)

        name = data.get("name")
        if name:
            existing = await self.repo.get_by_name(name)
            if existing:
                raise BusinessException(message=_("skill_package.error.name_exists"))

    async def _before_update(self, id: int, data: dict[str, Any]) -> None:
        """更新前校验：名称唯一性、系统技能包保护 / Before update: name uniqueness, system package protection."""
        await super()._before_update(id, data)
        _ensure_not_retired_online_search_package(data)

        pkg = await self.repo.get_by_id(id)
        if not pkg:
            raise NotFoundException(message=_("skill_package.error.not_found"))

        if pkg.tenant_id != self.tenant_id:
            raise BusinessException(message=_("skill_package.error.system_protected"))

        if pkg.is_system:
            protected = {"is_system", "is_active"}
            if protected & set(data.keys()):
                raise BusinessException(
                    message=_("skill_package.error.system_protected")
                )

        name = data.get("name")
        if name:
            existing = await self.repo.get_by_name(name, exclude_id=id)
            if existing:
                raise BusinessException(message=_("skill_package.error.name_exists"))

    async def _before_delete(self, id: int) -> None:
        """删除前校验：系统技能包不可删除、企业自有包保护 / Before delete: system package protected, tenant-owned only."""
        await super()._before_delete(id)

        pkg = await self.repo.get_by_id(id)
        if not pkg:
            raise NotFoundException(message=_("skill_package.error.not_found"))

        # 企业端只能删除自有包（tenant_id 与当前企业匹配）
        if pkg.tenant_id != self.tenant_id:
            raise BusinessException(message=_("skill_package.error.system_protected"))

        if pkg.is_system:
            raise BusinessException(message=_("skill_package.error.system_protected"))

        # 级联软删除技能包下的技能 / Cascade soft-delete skills under package
        await self.repo.cascade_soft_delete_skills(id, self._default_delete_level)

    async def promote_to_global(self, id: int) -> SkillPackage | None:
        """推进到总回收站，级联推进技能 / Promote to global recycle bin and cascade skills."""
        instance = await self.repo.promote_to_global_by_id(
            id,
            delete_level=self._default_delete_level,
        )
        if instance is None:
            return None

        await self.repo.cascade_promote_skills(id)
        return instance

    async def _after_restore(self, instance: SkillPackage) -> None:
        """恢复后：级联恢复技能包下的技能 / After restore: cascade restore skills."""
        await self.repo.cascade_restore_skills(instance.id)

    async def _after_permanent_delete(self, id: int) -> None:
        _schedule_storage_cleanup(self.db, id)

    async def get_with_skill_count(self, package_id: int) -> dict | None:
        """获取技能包详情及其技能数量 / Get package detail with skill count."""
        return await self.repo.get_with_skill_count(package_id)

    async def get_skill_counts_batch(self, package_ids: list[int]) -> dict[int, int]:
        """批量获取技能包的技能数量 / Batch get skill counts per package."""
        return await self.repo.get_skill_counts_batch(package_ids)

    async def get_active_packages(self) -> list[SkillPackage]:
        """获取当前企业所有已激活的技能包 / Get all active packages for current tenant."""
        return await self.repo.get_active_packages()

    async def get_catalog_list(
        self,
        spec: QuerySpec,
    ) -> tuple[list[SkillPackage], int]:
        """获取企业端只读技能包目录 / Get tenant read-only skill package catalog."""
        return await self.repo.query_list(spec, include_system=True)

    async def get_catalog_detail(self, package_id: int) -> dict | None:
        """获取企业端技能包详情 / Get tenant catalog package detail."""
        data = await self.repo.get_with_skill_count(package_id)
        if not data:
            return None
        data.pop("valves_config", None)
        return data

    async def get_resolved_tools(self, package_id: int) -> dict[str, Any]:
        """获取企业可见技能包解析后的工具列表 / Get resolved tools for a tenant-visible package."""
        pkg = await self.repo.get_by_id(package_id)
        if not pkg:
            raise NotFoundException(message=_("skill_package.error.not_found"))

        from app.services.ai.skill_service import SkillService

        skill_service = SkillService(self.db, self.tenant_id)
        skills = await skill_service.get_by_package_id(package_id)
        return await _build_resolved_tools_payload(self.db, pkg, skills)


class AdminSkillPackageService(
    GlobalService[SkillPackage, AdminSkillPackageRepository]
):
    """
    管理端技能包 Service / Admin skill package service.
    无企业隔离，供平台管理端全局查询和 CRUD 使用 / No tenant isolation, for admin CRUD.
    """

    model = SkillPackage
    repository_class = AdminSkillPackageRepository

    async def _before_create(self, data: dict[str, Any]) -> None:
        """创建前校验：名称唯一性 / Before create: name uniqueness."""
        await super()._before_create(data)
        _ensure_not_retired_online_search_package(data)

        data["tenant_id"] = None

        name = data.get("name")
        if name:
            existing = await self.repo.get_by_name_global(name=name)
            if existing:
                raise BusinessException(message=_("skill_package.error.name_exists"))

    async def _before_update(self, id: int, data: dict[str, Any]) -> None:
        """更新前校验：系统技能包关键属性保护 / Before update: system package key fields protected."""
        await super()._before_update(id, data)
        _ensure_not_retired_online_search_package(data)

        pkg = await self.repo.get_by_id(id)
        if not pkg:
            raise NotFoundException(message=_("skill_package.error.not_found"))

        if pkg.is_system:
            protected = {"is_system", "is_active"}
            if protected & set(data.keys()):
                raise BusinessException(
                    message=_("skill_package.error.system_protected")
                )

        name = data.get("name")
        if name:
            existing = await self.repo.get_by_name_global(
                name=name,
                exclude_id=id,
            )
            if existing:
                raise BusinessException(message=_("skill_package.error.name_exists"))

        if "tenant_id" in data and data.get("tenant_id") != pkg.tenant_id:
            new_tenant_id = data.get("tenant_id")
            await self.repo.cascade_update_skill_tenant_id(id, new_tenant_id)
            logger.info(
                "Cascade synced Skill.tenant_id to {} for package {}",
                new_tenant_id,
                id,
            )

    async def list_recommended_packages(self) -> list[SkillPackage]:
        """List active recommended packages for admin catalog surfaces."""
        return await self.repo.list_recommended_packages()

    async def _before_delete(self, id: int) -> None:
        """删除前校验：系统技能包不可删除，级联软删除技能 / Before delete: system protected, cascade soft-delete skills."""
        await super()._before_delete(id)

        pkg = await self.repo.get_by_id(id)
        if not pkg:
            raise NotFoundException(message=_("skill_package.error.not_found"))

        if pkg.is_system:
            raise BusinessException(message=_("skill_package.error.system_protected"))

        await self.repo.cascade_soft_delete_skills(id, self._default_delete_level)

    async def promote_to_global(self, id: int) -> SkillPackage | None:
        """推进到总回收站，级联推进技能 / Promote to global recycle bin and cascade skills."""
        instance = await self.repo.promote_to_global_by_id(
            id,
            delete_level=self._default_delete_level,
        )
        if instance is None:
            return None

        await self.repo.cascade_promote_skills(id)
        return instance

    async def _after_restore(self, instance: SkillPackage) -> None:
        """恢复后：级联恢复技能包下的技能 / After restore: cascade restore skills."""
        await self.repo.cascade_restore_skills(instance.id)

    async def _after_permanent_delete(self, id: int) -> None:
        _schedule_storage_cleanup(self.db, id)

    async def get_with_skill_count(self, package_id: int) -> dict | None:
        """获取技能包详情及其技能数量 / Get package detail with skill count."""
        return await self.repo.get_with_skill_count(package_id)

    async def get_skill_counts_batch(self, package_ids: list[int]) -> dict[int, int]:
        """批量获取技能包的技能数量 / Batch get skill counts per package."""
        return await self.repo.get_skill_counts_batch(package_ids)

    async def get_resolved_tools(self, package_id: int) -> dict[str, Any]:
        """
        获取技能包解析后的工具列表 / Get resolved tools for a skill package.

        统一复用 SkillResolver，覆盖 toolkit 与插件注册技能，避免控制器层手工解析。
        Reuse SkillResolver for both toolkit and plugin-backed skills instead of
        performing ad-hoc parsing in controller.
        """
        pkg = await self.repo.get_by_id(package_id)
        if not pkg:
            raise NotFoundException(message=_("skill_package.error.not_found"))

        from app.services.ai.skill_service import AdminSkillService

        skill_service = AdminSkillService(self.db)
        skills = await skill_service.get_by_package_id(package_id)
        return await _build_resolved_tools_payload(self.db, pkg, skills)

    async def get_select_options(
        self,
        search: str = "",
        limit: int = 50,
        tree: bool = False,
        parent_id: int | None = None,
        page: int = 1,
        page_size: int = 20,
        **filters: Any,
    ) -> SelectResponse:
        """管理端下拉选项，自动排除系统内部技能包 / Admin select options, exclude internal system packages."""
        filters.setdefault("is_system", False)
        return await super().get_select_options(
            search=search,
            limit=limit,
            tree=tree,
            parent_id=parent_id,
            page=page,
            page_size=page_size,
            **filters,
        )


__all__ = ["SkillPackageService", "AdminSkillPackageService"]
