"""Behavioral regressions for the production-shaped visual audit read model."""

from decimal import Decimal

import pytest

from app.models.ai.call_log import AICallLog
from app.repositories.ai.call_log_repository_enrichment import enrich_logs_to_dicts
from app.services.ai.call_log_service import CallLogService
from app.services.ai.runtime_diagnostics_service import RuntimeDiagnosticsService

pytestmark = [pytest.mark.behavioral, pytest.mark.asyncio]


def row():
    return AICallLog(
        id=1,
        tenant_id=5,
        user_type="tenant_admin",
        actor_user_type="tenant_admin",
        request_type="chat",
        call_type="internal_tool",
        latency_ms=59776,
        status="failed",
        total_tokens=0,
        input_tokens=0,
        output_tokens=0,
        cost=Decimal(0),
        request_metadata={
            "request": {
                "task": "business_vision",
                "internal": True,
                "call_type": "internal_tool",
                "turn_diagnostics": {"turn_outcome": "failed"},
            },
            "response": {"error_type": "CancelledError", "status": "failed"},
            "caller_snapshot": {"user_type": "tenant_admin"},
        },
    )


async def present(item, detail=True):
    result = await enrich_logs_to_dicts(
        None,
        [item],
        include_tenant_names=False,
        include_caller_names=True,
        include_payload=detail,
        platform_tenant_id=0,
        platform_usage_tenant_name="platform",
    )
    return result[0]


@pytest.mark.parametrize("detail", [True, False])
async def test_unattributed_interruption_never_invents_a_user_or_measured_zeros(detail):
    item = row()
    payload = await present(item, detail)
    assert payload["vision"] == {
        "trigger": None,
        "job_id": None,
        "outcome": "interrupted",
        "usage_known": False,
        "usage_mode": None,
    }
    assert all(
        payload[k] is None
        for k in (
            "caller_id",
            "caller_type",
            "caller_name",
            "cost",
            "total_tokens",
            "input_tokens",
            "output_tokens",
        )
    )
    assert payload["latency_ms"] == 59776
    assert "turn_diagnostics" not in str(payload)
    assert item.input_tokens == 0 and item.billing_tenant_id is None
    root = RuntimeDiagnosticsService._build_business_vision_root_cause(item)
    assert root["cause_code"] == "interrupted"
    assert root["evidence"][0]["usage"]["known"] is False
    assert root["evidence"][0]["usage"]["total_tokens"] is None


async def test_invalid_output_preserves_real_usage_and_verified_automatic_actor():
    item = row()
    item.billing_tenant_id = 5
    item.actor_user_id = item.user_id = 30
    item.request_metadata.update(
        caller_snapshot={
            "user_id": 30,
            "user_type": "tenant_admin",
            "username": "sample",
        },
        response={
            "error_type": "BusinessVisionInvalidResponse",
            "usage_mode": "actual",
        },
    )
    item.request_metadata["request"].update(job_id=4, trigger="automatic")
    item.input_tokens, item.output_tokens, item.total_tokens = 500, 10, 510
    item.cost = Decimal("0.000021")
    payload = await present(item)
    assert (payload["caller_id"], payload["caller_name"]) == (30, "sample")
    assert payload["vision"] == {
        "trigger": "automatic",
        "job_id": 4,
        "outcome": "invalid_response",
        "usage_known": True,
        "usage_mode": "actual",
    }
    assert payload["cost"] == 0.000021 and payload["total_tokens"] == 510
    assert (
        RuntimeDiagnosticsService._build_business_vision_root_cause(item)["cause_code"]
        == "business_vision_invalid_response"
    )


async def test_ordinary_chat_and_unknown_metadata_are_not_vision():
    item = row()
    item.request_metadata["request"]["internal"] = False
    payload = await present(item)
    assert "vision" not in payload
    assert payload["total_tokens"] == 0
    assert payload["request_data"] == item.request_metadata["request"]


async def test_vision_audit_does_not_inject_conversation_diagnostics():
    req = row().request_metadata["request"]
    assert (
        CallLogService._build_turn_diagnostics(
            request_data=req, response_data={}, status="failed", error_message=None
        )
        == {}
    )
    req.update(trigger="manual", job_id=True)
    item = row()
    item.request_metadata["request"] = req
    item.request_metadata["response"] = {"error_type": "CustomUnsafeExceptionName"}
    payload = await present(item)
    assert payload["vision"]["job_id"] is None and payload["vision"]["trigger"] is None
    assert payload["vision"]["outcome"] == "failed"
    assert "CustomUnsafe" not in str(
        RuntimeDiagnosticsService._build_business_vision_root_cause(item)
    )


@pytest.mark.parametrize("different", ["snapshot", "billing", "actor"])
async def test_mismatched_actor_cannot_appear_as_a_verified_caller(different):
    item = row()
    item.billing_tenant_id = 6 if different == "billing" else 5
    item.actor_user_id = 30
    item.user_id = 31 if different == "actor" else 30
    item.request_metadata["caller_snapshot"] = {
        "user_id": 31 if different == "snapshot" else 30,
        "username": "wrong-actor",
        "user_type": "tenant_admin",
    }
    payload = await present(item)
    assert payload["caller_id"] is None and "wrong-actor" not in str(payload)
