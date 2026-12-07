"""Checks required before enabling application-managed certificate renewal."""

from sqlalchemy import select

from app.core.i18n import _
from app.enums.error_code import ErrorCode
from app.exceptions import BusinessException
from app.models.system.task_definition import TaskDefinition
from app.services.system.dns_provider import ensure_dns_provider_ready


async def ensure_ssl_renewal_ready(db) -> None:
    await ensure_dns_provider_ready(db)
    definition = await db.scalar(
        select(TaskDefinition).where(
            TaskDefinition.handler_path
            == "app.tasks.ssl_tasks.task_check_ssl_renewals",
            TaskDefinition.is_enabled.is_(True),
        )
    )
    if not definition or not (
        (
            definition.default_schedule_type == "cron"
            and definition.default_cron_expression
        )
        or (
            definition.default_schedule_type == "interval"
            and definition.default_interval_seconds
        )
    ):
        raise BusinessException(
            message=_("ssl_certificate.renewal_schedule_unavailable"),
            code=ErrorCode.VALIDATION_ERROR,
        )
