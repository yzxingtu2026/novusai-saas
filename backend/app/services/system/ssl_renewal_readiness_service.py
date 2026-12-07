"""Check the configured per-domain SSL inspection before enabling renewal."""

from celery.schedules import ParseException

from app.core.i18n import _
from app.enums import ErrorCode
from app.enums.task import ScheduleTypeEnum, TaskDefinitionTypeEnum
from app.exceptions import BusinessException
from app.models.system.task_definition import TaskDefinition
from app.repositories.system.task_definition_repository import TaskDefinitionRepository

_SSL_RENEWAL_TASK_CODE = "task.task_check_ssl_renewals.77a21f23"
_SSL_RENEWAL_HANDLER = "app.tasks.ssl_tasks.task_check_ssl_renewals"


def _has_usable_schedule(definition: TaskDefinition | None) -> bool:
    from app.tasks.scheduler import PLATFORM_SCHEDULE_SCOPES, parse_cron_expression

    if (
        not definition
        or not definition.is_enabled
        or definition.is_deleted
        or not definition.is_system_builtin
        or definition.definition_type != TaskDefinitionTypeEnum.SYSTEM.value
        or definition.owner_tenant_id is not None
        or definition.scope not in PLATFORM_SCHEDULE_SCOPES
        or definition.handler_path != _SSL_RENEWAL_HANDLER
        or definition.default_args
        or definition.default_kwargs
    ):
        return False
    if definition.default_schedule_type == ScheduleTypeEnum.INTERVAL.value:
        return bool(
            definition.default_interval_seconds
            and definition.default_interval_seconds > 0
        )
    if (
        definition.default_schedule_type != ScheduleTypeEnum.CRON.value
        or not definition.default_cron_expression
    ):
        return False
    try:
        parse_cron_expression(definition.default_cron_expression)
    except (ValueError, ParseException):
        return False
    return True


async def ensure_ssl_renewal_schedule_ready(db) -> None:
    """Validate Beat's persisted definition, without asserting its runtime health."""
    definition = await TaskDefinitionRepository(db).get_by_code(_SSL_RENEWAL_TASK_CODE)
    if not _has_usable_schedule(definition):
        raise BusinessException(
            message=_("ssl_certificate.renewal_schedule_not_ready"),
            code=ErrorCode.CONFLICT,
            status_code=409,
        )
