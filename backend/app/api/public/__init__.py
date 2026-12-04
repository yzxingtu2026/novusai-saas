"""
公开 API 路由模块 / Public API router module.

聚合所有无需认证的公开 API 路由 / Aggregates all unauthenticated public API routes.
"""

from fastapi import APIRouter

from app.api.public.attachments import router as attachments_router
from app.api.public.captcha import router as captcha_router
from app.api.public.domain_proof import router as domain_proof_router
from app.api.public.health import router as health_router
from app.api.public.login_provider import router as login_provider_router
from app.api.public.platform import router as platform_router
from app.api.public.tenant import router as tenant_router

# 创建公开 API 路由器 / Create public API router
public_router = APIRouter()

# 注册子路由 / Register sub-routers
public_router.include_router(health_router)
public_router.include_router(login_provider_router)
public_router.include_router(tenant_router)
public_router.include_router(captcha_router)
public_router.include_router(platform_router)
public_router.include_router(attachments_router)
public_router.include_router(domain_proof_router)


__all__ = ["public_router"]
