"""Chat entrypoint helper for the AI gateway facade."""

from __future__ import annotations

import asyncio
import time
from contextlib import nullcontext
from typing import Any

from anyio import fail_after

from app.ai.business_vision_policy import (
    authorized_model,
    image_url,
    ready_model,
    valid_answer,
    vision_key,
    vision_log_data,
)
from app.ai.exceptions import AIGatewayError
from app.ai.gateway_support.adapter_support import build_adapter_extra
from app.ai.gateway_support.call_log_bridge import GatewayCallLogBridge
from app.ai.gateway_support.failover_orchestrator import (
    build_gateway_fallback_requirements,
    scrub_gateway_failover_runtime_kwargs,
)
from app.ai.quota_exceptions import QuotaExceeded
from app.ai.rate_limiter import RateLimitExceeded
from app.ai.types import ChatMessage, ChatResponse, messages_to_dicts
from app.ai.usage_mode import resolve_chat_usage
from app.core.i18n import _
from app.core.logging import LogManager
from app.enums.ai import CallStatusEnum, CallTypeEnum, RequestTypeEnum
from app.exceptions import BusinessException, NotFoundException

logger = LogManager.get_logger("ai")


async def _settle_chat_usage(gateway: Any, redacted: bool, **usage: Any) -> None:
    """Never resend an already completed visual request because a meter failed."""
    if not redacted:
        await gateway.usage_recorder.record_usage_and_adjust(**usage)
        return
    try:
        with fail_after(5, shield=True):
            await gateway.usage_recorder.record_usage_and_adjust(**usage)
    except Exception as exc:
        logger.error(
            "Business vision metering incomplete: tenant={} model={} error_type={}",
            usage["tenant_id"],
            usage["model_id"],
            type(exc).__name__,
        )


async def execute_chat(
    gateway: Any,
    *,
    provider_code: str,
    messages: list[ChatMessage],
    model: str,
    temperature: float = 0.7,
    max_tokens: int | None = None,
    top_p: float = 1.0,
    stream: bool = False,
    tools: list[dict] | None = None,
    tool_choice: str | None = None,
    all_tool_names: list[str] | None = None,
    tool_use_policy_family: str | None = None,
    tool_use_policy_mode: str | None = None,
    allowed_tool_names: list[str] | None = None,
    breach_retry_result: str | None = None,
    tenant_id: int | None = None,
    user_id: int | None = None,
    user_type: str | None = None,
    agent_id: int | None = None,
    conversation_id: int | None = None,
    billing_context: dict | None = None,
    routed_model_id: int | None = None,
    route_reason: str | None = None,
    call_type: str = CallTypeEnum.MAIN_CHAT.value,
    cache_enabled: bool = True,
    allow_failover: bool = True,
    redact_call_content: bool = False,
    call_log_metadata: dict[str, Any] | None = None,
    adapter_registry: Any,
    token_counter: Any,
    cost_calculator: Any,
    usage_recorder_cls: Any,
    response_cache: Any,
    settings_obj: Any,
    **kwargs: Any,
) -> ChatResponse:
    """Execute the chat call chain for AIGateway.chat()."""
    start_time = time.time()

    if redact_call_content:
        if type(tenant_id) is not int or tenant_id <= 0:
            raise BusinessException(
                message=_("ai.error.business_vision.tenant_required")
            )
        provider = await gateway.provider_repo.get_by_code(provider_code)
        if not provider or not (
            api_key := await vision_key(gateway.api_key_repo, provider.id, tenant_id)
        ):
            raise BusinessException(
                message=_("ai.error.business_vision.not_configured")
            )
    else:
        provider, api_key = await gateway.get_provider_and_key(provider_code, tenant_id)
    ai_model = await gateway._get_model(model, provider.id)

    if not ai_model:
        raise NotFoundException(message=_("ai.error.model_not_found"))

    model_id = ai_model.id
    if redact_call_content:
        from app.ai.adapters.openai_adapter import OpenAIAdapter

        call_log_metadata = vision_log_data(call_log_metadata)
        if (
            call_type != CallTypeEnum.INTERNAL_TOOL.value
            or ai_model.id != call_log_metadata.get("model_id")
            or provider.id != call_log_metadata.get("provider_id")
            or ai_model.code != model
            or provider.code != provider_code
            or not ready_model(ai_model, provider)
            or not authorized_model(ai_model, tenant_id)
            or adapter_registry.get_adapter(provider.type) is not OpenAIAdapter
            or stream
            or tools
            or tool_choice
        ):
            raise BusinessException(
                message=_("ai.error.business_vision.model_unavailable")
            )
        image_url(messages)
        cache_enabled = allow_failover = False
        kwargs = {"supports_vision": True, "_runtime_client_max_retries_override": 0}
    should_meter_usage = GatewayCallLogBridge.should_meter_usage(tenant_id)
    should_record_call_log = GatewayCallLogBridge.should_record_call_log(tenant_id)
    default_call_user_type = GatewayCallLogBridge.resolve_call_user_type(
        tenant_id, user_type
    )
    resolved_billing_context = GatewayCallLogBridge.resolve_billing_context(
        tenant_id,
        user_id=user_id,
        user_type=default_call_user_type,
        billing_context=billing_context,
    )
    identity_unverified = bool(
        redact_call_content
        and resolved_billing_context.get("identity_unverified") is True
    )
    if identity_unverified:
        resolved_billing_context["actor_user_type"] = None
    call_user_type = (
        None
        if identity_unverified
        else default_call_user_type
    )

    use_cache = cache_enabled and temperature == 0 and not stream
    cache_key = None

    if use_cache:
        cache_key = response_cache._generate_cache_key(
            provider_code=provider_code,
            model=model,
            messages=messages_to_dicts(messages),
            temperature=temperature,
            top_p=top_p,
            max_tokens=max_tokens,
            tools=tools,
            tool_choice=tool_choice,
        )

        cached_response = await response_cache.get(cache_key)
        if cached_response:
            logger.info("Cache hit: key={}", cache_key)
            api_key.mark_last_used()
            await gateway.db.flush()
            return ChatResponse(**cached_response)

    estimated_input = 0
    metering_context = None
    if should_meter_usage or should_record_call_log:
        estimated_input = token_counter.count_messages_tokens(
            messages_to_dicts(messages)
        )
    if should_meter_usage and not redact_call_content:
        metering_context = await gateway.usage_recorder.check_rate_and_quota(
            tenant_id, model_id, ai_model, estimated_input
        )

    metered_model_id = model_id
    GatewayCallLogBridge.warn_policy_not_loaded(
        tools=tools,
        tool_choice=tool_choice,
        conversation_id=conversation_id,
        agent_id=agent_id,
    )
    try:
        if redact_call_content and should_meter_usage:
            with fail_after(10, shield=True):
                metering_context = await gateway.usage_recorder.check_rate_and_quota(
                    tenant_id, model_id, ai_model, estimated_input
                )
        response, retry_count, used_api_key = await gateway._execute_with_retry(
            provider=provider,
            api_key=api_key,
            model=model,
            call_fn=lambda adapter: gateway._call_chat_adapter(
                adapter=adapter,
                provider=provider,
                messages=messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                top_p=top_p,
                stream=stream,
                tools=tools,
                tool_choice=tool_choice,
                extra_kwargs=kwargs,
            ),
            tenant_id=tenant_id,
            adapter_extra={
                **build_adapter_extra(
                    db=gateway.db,
                    ai_model=ai_model,
                    tenant_id=tenant_id,
                ),
                **({"internal_redact_content": True} if redact_call_content else {}),
            },
            **({"max_retries": 0} if redact_call_content else {}),
        )
    except (
        AIGatewayError,
        asyncio.CancelledError,
        TimeoutError,
        RateLimitExceeded,
        QuotaExceeded,
    ) as original_error:
        if redact_call_content:
            # BusinessVisionService uses a dedicated transaction. The queue defers
            # failure events until commit. Preserve them even under a cancelled deadline.
            with fail_after(10, shield=True):
                if metering_context is not None:
                    await _settle_chat_usage(
                        gateway,
                        redact_call_content,
                        tenant_id=tenant_id,
                        model_id=model_id,
                        request_type=RequestTypeEnum.CHAT.value,
                        input_tokens=0,
                        output_tokens=0,
                        total_tokens=0,
                        cost=0,
                        estimated_input=estimated_input,
                        latency_ms=int((time.time() - start_time) * 1000),
                        metering_context=metering_context,
                    )
                await gateway.usage_recorder.log_call_failure(
                    error=original_error,
                    start_time=start_time,
                    provider=provider,
                    model=model,
                    model_id=model_id,
                    messages=[],
                    temperature=temperature,
                    max_tokens=max_tokens,
                    top_p=top_p,
                    tools=None,
                    request_type=RequestTypeEnum.CHAT.value,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    user_type=call_user_type,
                    billing_context=resolved_billing_context,
                    call_type=call_type,
                    redact_content=True,
                    safe_metadata={
                        **(call_log_metadata or {}),
                        **(
                            {"interrupted": True}
                            if isinstance(original_error, asyncio.CancelledError)
                            else {}
                        ),
                    },
                )
                await gateway.db.commit()
            raise
        if not isinstance(original_error, AIGatewayError):
            raise
        await gateway.failover.record_provider_runtime_failure(
            provider.id,
            model_id=model_id,
            error=original_error,
        )
        fallback_model = (
            await gateway.failover.get_fallback_model(
                model_id,
                **build_gateway_fallback_requirements(
                    messages=messages,
                    tools=tools,
                    estimated_input=estimated_input,
                ),
            )
            if allow_failover
            else None
        )
        if not fallback_model:
            await gateway.usage_recorder.log_call_failure(
                error=original_error,
                start_time=start_time,
                provider=provider,
                model=model,
                model_id=model_id,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                top_p=top_p,
                tools=tools,
                tool_choice=tool_choice,
                selected_tool_names=[
                    ((tool.get("function", {}) or {}).get("name"))
                    for tool in (tools or [])
                    if isinstance(tool, dict)
                ],
                all_tool_names=all_tool_names,
                tool_use_policy_family=tool_use_policy_family,
                tool_use_policy_mode=tool_use_policy_mode,
                allowed_tool_names=allowed_tool_names,
                breach_retry_result=breach_retry_result,
                request_type=RequestTypeEnum.CHAT.value,
                tenant_id=tenant_id,
                user_id=user_id,
                user_type=call_user_type,
                agent_id=agent_id,
                conversation_id=conversation_id,
                billing_context=GatewayCallLogBridge.merge_model_provider_snapshots(
                    resolved_billing_context,
                    provider=provider,
                    ai_model=ai_model,
                ),
                routed_model_id=routed_model_id,
                route_reason=route_reason,
                call_type=call_type,
            )
            raise

        logger.info(
            "Fallback attempt: original_model={} fallback_model={}",
            model,
            fallback_model.code,
        )

        try:
            fallback_extra_kwargs = scrub_gateway_failover_runtime_kwargs(kwargs)
            fb_provider, fb_api_key = await gateway.get_provider_and_key(
                fallback_model.provider.code, tenant_id
            )
            response, retry_count, used_api_key = await gateway._execute_with_retry(
                provider=fb_provider,
                api_key=fb_api_key,
                model=fallback_model.code,
                call_fn=lambda adapter: gateway._call_chat_adapter(
                    adapter=adapter,
                    provider=fb_provider,
                    messages=messages,
                    model=fallback_model.code,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    top_p=top_p,
                    stream=stream,
                    tools=tools,
                    tool_choice=tool_choice,
                    extra_kwargs=fallback_extra_kwargs,
                ),
                tenant_id=tenant_id,
                adapter_extra={
                    **build_adapter_extra(
                        db=gateway.db,
                        ai_model=fallback_model,
                        tenant_id=tenant_id,
                    ),
                },
            )
            provider = fb_provider
            api_key = fb_api_key
            ai_model = fallback_model
            model_id = fallback_model.id
            model = fallback_model.code
            logger.info("Fallback succeeded: fallback_model={}", fallback_model.code)
        except (AIGatewayError, NotFoundException, BusinessException):
            logger.warning(
                "Fallback failed: fallback_model={}",
                fallback_model.code,
            )
            await gateway.usage_recorder.log_call_failure(
                error=original_error,
                start_time=start_time,
                provider=provider,
                model=model,
                model_id=model_id,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                top_p=top_p,
                tools=tools,
                tool_choice=tool_choice,
                selected_tool_names=[
                    ((tool.get("function", {}) or {}).get("name"))
                    for tool in (tools or [])
                    if isinstance(tool, dict)
                ],
                all_tool_names=all_tool_names,
                tool_use_policy_family=tool_use_policy_family,
                tool_use_policy_mode=tool_use_policy_mode,
                allowed_tool_names=allowed_tool_names,
                breach_retry_result=breach_retry_result,
                request_type=RequestTypeEnum.CHAT.value,
                tenant_id=tenant_id,
                user_id=user_id,
                user_type=call_user_type,
                agent_id=agent_id,
                conversation_id=conversation_id,
                billing_context=GatewayCallLogBridge.merge_model_provider_snapshots(
                    resolved_billing_context,
                    provider=provider,
                    ai_model=ai_model,
                ),
                routed_model_id=routed_model_id,
                route_reason=route_reason,
                call_type=call_type,
            )
            raise original_error from None

    latency_ms = int((time.time() - start_time) * 1000)

    rejected_answer = redact_call_content and not valid_answer(response)
    usage = resolve_chat_usage(
        messages=messages,
        output_text="" if rejected_answer else response.message.content or "",
        input_tokens=response.input_tokens,
        output_tokens=response.output_tokens,
        total_tokens=response.total_tokens,
        estimated_input=estimated_input,
    )
    input_tokens = usage.input_tokens
    output_tokens = usage.output_tokens
    total_tokens = usage.total_tokens

    if redact_call_content:
        response.input_tokens = input_tokens
        response.output_tokens = output_tokens
        response.total_tokens = total_tokens
    cost = cost_calculator.calculate_cost(ai_model, input_tokens, output_tokens)
    GatewayCallLogBridge.attach_runtime_metadata(
        response,
        provider=provider,
        ai_model=ai_model,
    )
    response.metadata["usage_mode"] = usage.usage_mode

    if should_meter_usage:
        assert tenant_id is not None
        await _settle_chat_usage(
            gateway,
            redact_call_content,
            tenant_id=tenant_id,
            model_id=metered_model_id,
            request_type=RequestTypeEnum.CHAT.value,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cost=cost,
            estimated_input=estimated_input,
            latency_ms=latency_ms,
            user_id=user_id,
            metering_context=metering_context,
        )

    with fail_after(10, shield=True) if redact_call_content else nullcontext():
        await gateway.api_key_repo.record_successful_usage(used_api_key)

    if should_record_call_log:
        try:
            assert tenant_id is not None
            if redact_call_content:
                request_data = vision_log_data(call_log_metadata)
                response_data = {
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": total_tokens,
                    "usage_mode": usage.usage_mode,
                    **(
                        {
                            "status": "invalid_response",
                            "error_type": "BusinessVisionInvalidResponse",
                        }
                        if rejected_answer
                        else {}
                    ),
                }
            else:
                request_data = GatewayCallLogBridge.build_request_log_data(
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    top_p=top_p,
                    tools=tools,
                    tool_choice=tool_choice,
                    all_tool_names=all_tool_names,
                    retry_count=retry_count,
                    tool_use_policy_family=tool_use_policy_family,
                    tool_use_policy_mode=tool_use_policy_mode,
                    allowed_tool_names=allowed_tool_names,
                    breach_retry_result=breach_retry_result,
                )
                response_data = usage_recorder_cls.serialize_response(response)

            with fail_after(10, shield=True) if redact_call_content else nullcontext():
                await gateway.usage_recorder.call_log_service.log_call_async(
                    tenant_id=tenant_id,
                    model_id=model_id,
                    provider_id=provider.id,
                    request_type=RequestTypeEnum.CHAT.value,
                    request_data=request_data,
                    response_data=response_data,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    total_tokens=total_tokens,
                    cost=cost,
                    latency_ms=latency_ms,
                    status=CallStatusEnum.FAILED.value
                    if rejected_answer
                    else CallStatusEnum.SUCCESS.value,
                    user_id=user_id,
                    user_type=call_user_type,
                    agent_id=agent_id,
                    conversation_id=conversation_id,
                    billing_context=GatewayCallLogBridge.merge_model_provider_snapshots(
                        resolved_billing_context,
                        provider=provider,
                        ai_model=ai_model,
                    ),
                    routed_model_id=routed_model_id,
                    route_reason=route_reason,
                    call_type=call_type,
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "AI call log enqueue failed: {}",
                type(exc).__name__ if redact_call_content else str(exc),
            )

    with fail_after(10, shield=True) if redact_call_content else nullcontext():
        await gateway.db.commit()

    if use_cache and cache_key:
        try:
            await response_cache.set(
                cache_key=cache_key,
                response_data=usage_recorder_cls.serialize_response(response),
                ttl=settings_obj.AI_CACHE_TTL,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Cache set failed: {}", str(exc))

    return response


__all__ = ["execute_chat"]
