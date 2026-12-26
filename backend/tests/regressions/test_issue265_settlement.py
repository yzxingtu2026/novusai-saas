"""Isolated regression coverage for Issue #265 settlement paths."""

from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

pytestmark = pytest.mark.structural


@pytest.fixture
def mock_db():
    return AsyncMock()


@pytest.mark.asyncio
async def test_second_hard_quota_cancellation_rolls_back_first_precharge(mock_db):
    from app.ai.quota_manager import QuotaManager

    manager = QuotaManager(mock_db)
    rules = [
        SimpleNamespace(id=1, model_id=4, period="daily", quota_type="hard", limit=500),
        SimpleNamespace(
            id=2, model_id=4, period="monthly", quota_type="hard", limit=900
        ),
    ]
    check_usage = AsyncMock(side_effect=[-1, asyncio.CancelledError()])

    with (
        patch.object(
            manager, "_get_effective_quotas", new=AsyncMock(return_value=rules)
        ),
        patch(
            "app.ai.quota_manager.UsageTracker.check_and_record_usage",
            new=check_usage,
        ),
        patch(
            "app.ai.quota_manager.UsageTracker.adjust_usage_for_period",
            new=AsyncMock(),
        ) as rollback,
        pytest.raises(asyncio.CancelledError),
    ):
        await manager.check_quota(
            tenant_id=7,
            model_id=4,
            estimated_tokens=150,
            request_stat_date=date(2026, 12, 26),
        )

    rollback.assert_awaited_once_with(
        tenant_id=7,
        model_id=4,
        estimated_tokens=150,
        actual_tokens=0,
        period="daily",
        stat_date=date(2026, 12, 26),
    )


@pytest.mark.asyncio
async def test_tpm_adjustment_failure_does_not_skip_quota_settlement(mock_db):
    from app.ai.quota_models import QuotaCheckResult
    from app.ai.usage_recorder_context import UsageMeteringContext
    from app.ai.usage_recorder_core import UsageRecorder

    recorder = UsageRecorder(mock_db)
    recorder.quota_manager.adjust_usage = AsyncMock()
    context = UsageMeteringContext(
        request_minute_key=123,
        request_stat_date=date(2026, 12, 26),
        quota_check=QuotaCheckResult(),
    )
    with patch(
        "app.ai.usage_recorder_core.RateLimiter.adjust_tpm_after_response",
        new=AsyncMock(side_effect=RuntimeError("redis unavailable")),
    ) as adjust_tpm:
        await recorder.record_usage_and_adjust(
            tenant_id=7,
            model_id=4,
            request_type="chat",
            input_tokens=150,
            output_tokens=87,
            total_tokens=237,
            cost=0,
            estimated_input=150,
            latency_ms=1,
            metering_context=context,
        )

    adjust_tpm.assert_awaited_once()
    recorder.quota_manager.adjust_usage.assert_awaited_once_with(
        tenant_id=7,
        model_id=4,
        estimated_tokens=150,
        actual_tokens=237,
        quota_result=context.quota_check,
        stat_date=date(2026, 12, 26),
    )


@pytest.mark.asyncio
async def test_successful_key_usage_does_not_commit_callers_transaction():
    from app.repositories.ai.api_key_repository import ProviderApiKeyRepository

    db = Mock()
    db.execute = AsyncMock()
    db.commit = AsyncMock()
    repository = ProviderApiKeyRepository(db)

    await repository.record_successful_usage(SimpleNamespace(id=19))

    db.execute.assert_awaited_once()
    db.commit.assert_not_awaited()


def test_invalid_business_vision_response_has_specific_provider_error_type():
    from app.ai.exceptions import BusinessVisionInvalidResponse, ProviderError

    error = BusinessVisionInvalidResponse()

    assert isinstance(error, ProviderError)
    assert error.error_code == "business_vision_invalid_response"


@pytest.mark.asyncio
async def test_disabled_rate_limits_and_expired_windows_are_not_recreated(monkeypatch):
    from app.ai.rate_limiter import RateLimiter, RateLimitReservation

    redis = AsyncMock()
    monkeypatch.setattr("app.ai.rate_limiter.get_redis", AsyncMock(return_value=redis))
    reservation = await RateLimiter.check_and_record(7, 4, 0, 0, 150, current_time=126)
    assert reservation == RateLimitReservation()
    await RateLimiter.adjust_tpm_after_response(7, 4, 150, 237, reservation=reservation)
    redis.eval.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("rejection", [200, asyncio.CancelledError()])
async def test_rpm_member_released_on_failed_tpm(monkeypatch, rejection):
    from app.ai.rate_limiter import RateLimiter, RateLimitExceeded

    redis = AsyncMock()
    redis.eval.side_effect = [-1, rejection]
    monkeypatch.setattr("app.ai.rate_limiter.get_redis", AsyncMock(return_value=redis))
    with pytest.raises(
        RateLimitExceeded if isinstance(rejection, int) else asyncio.CancelledError
    ):
        await RateLimiter.check_and_record(7, 4, 10, 100, 150, current_time=126)
    redis.zrem.assert_awaited_once_with(
        "ai:rate_limit:rpm:7:4", redis.eval.await_args_list[0].args[-2]
    )


@pytest.mark.asyncio
async def test_adjustment_is_scoped_to_original_bucket(monkeypatch):
    from app.ai.rate_limiter import RateLimiter, RateLimitReservation

    redis = AsyncMock()
    monkeypatch.setattr("app.ai.rate_limiter.get_redis", AsyncMock(return_value=redis))
    key = "ai:rate_limit:tpm:7:4:11"
    reservation = RateLimitReservation(tpm_key=key)
    for tenant, model, minute in [(8, 4, 11), (7, 5, 11), (7, 4, 12)]:
        await RateLimiter.adjust_tpm_after_response(
            tenant, model, 150, 237, minute, reservation
        )
    redis.eval.assert_not_awaited()
    await RateLimiter.adjust_tpm_after_response(7, 4, 150, 237, 11, reservation)
    redis.eval.assert_awaited_once_with(RateLimiter._TPM_ADJUST_LUA, 1, key, "87")
