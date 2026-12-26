"""Safe, read-only display of background image calls, including legacy failures."""

from __future__ import annotations

from typing import Any


def is_vision_request(request: Any) -> bool:
    return (
        isinstance(request, dict)
        and request.get("task") == "business_vision"
        and request.get("internal") is True
        and request.get("call_type") == "internal_tool"
    )


def vision_details(item: Any) -> dict[str, Any] | None:
    metadata = getattr(item, "request_metadata", None)
    if not isinstance(metadata, dict) or not is_vision_request(metadata.get("request")):
        return None
    request = metadata["request"]
    response = metadata.get("response")
    if not isinstance(response, dict):
        response = {}
    error = response.get("error_type")
    if item.status == "success":
        outcome = "success"
    elif error == "CancelledError" or response.get("status") == "interrupted":
        outcome = "interrupted"
    elif item.status == "timeout" or error in (
        "TimeoutError",
        "APITimeoutError",
        "ReadTimeout",
    ):
        outcome = "timeout"
    elif (
        error == "BusinessVisionInvalidResponse"
        or response.get("status") == "invalid_response"
    ):
        outcome = "invalid_response"
    else:
        outcome = "failed"
    job_id, trigger = request.get("job_id"), request.get("trigger")
    if type(job_id) is not int or job_id <= 0 or trigger not in ("manual", "automatic"):
        job_id = trigger = None
    mode = response.get("usage_mode")
    if mode not in ("actual", "estimated"):
        mode = None
    # Older failures used zero for both accounting release and missing usage.
    # Actual provider counts can also exist when the answer could not be used.
    tokens = [
        getattr(item, field, None)
        for field in ("input_tokens", "output_tokens", "total_tokens")
    ]
    measured = all(type(value) is int and value >= 0 for value in tokens) and (
        mode == "actual" or (mode is None and tokens[-1] > 0)
    )
    return {
        "job_id": job_id,
        "trigger": trigger,
        "outcome": outcome,
        "usage_known": measured,
        "usage_mode": mode,
    }
