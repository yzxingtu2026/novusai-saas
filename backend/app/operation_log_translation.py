"""Operation-log labels shared by query and response projections."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any


def translate_log_field(key: str | None, prefix: str) -> str | None:
    """Translate a stored log token, falling back to the token itself."""
    if not key:
        return None

    from app.core.i18n import _

    i18n_key = f"{prefix}.{key}"
    translated = _(i18n_key)
    return key if translated == i18n_key else translated


def translate_operation_log_action(
    action: str | None,
    module: str | None,
) -> str | None:
    """Resolve an action label using the same precedence as list queries."""
    if not action:
        return None

    generic = translate_log_field(action, "enum.operation")
    if generic != action:
        return generic

    if module:
        module_action = translate_log_field(f"{module}.{action}", "action")
        if module_action != f"{module}.{action}":
            return module_action

    return action


def _nested_mapping(*keys: str) -> dict[str, Any]:
    from app.core.i18n import get_translations

    value: Any = get_translations()
    for key in keys:
        if not isinstance(value, dict):
            return {}
        value = value.get(key, {})
    return value if isinstance(value, dict) else {}


def iter_translated_operation_log_modules() -> Iterator[tuple[str, str]]:
    """Yield module codes and labels available in the current locale."""
    yield from _nested_mapping("enum", "log_module").items()


def iter_translated_operation_log_actions() -> Iterator[tuple[str, str]]:
    """Yield generic action codes and labels available in the current locale."""
    yield from _nested_mapping("enum", "operation").items()


def iter_translated_module_actions() -> Iterator[tuple[str, str, str]]:
    """Yield module-specific action codes and labels for the current locale."""
    for module, actions in _nested_mapping("action").items():
        if not isinstance(actions, dict):
            continue
        for action, label in actions.items():
            if isinstance(label, str):
                yield module, action, label


__all__ = [
    "iter_translated_module_actions",
    "iter_translated_operation_log_actions",
    "iter_translated_operation_log_modules",
    "translate_log_field",
    "translate_operation_log_action",
]
