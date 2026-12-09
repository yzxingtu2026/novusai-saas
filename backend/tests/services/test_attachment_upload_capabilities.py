from unittest.mock import AsyncMock

import pytest

from app.services.common.storage_config_resolver import StorageConfigResolver
from app.storage.base import StorageConfig


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("driver", "options", "expected"),
    [
        ("qiniu-kodo", {"is_private": True}, ["private"]),
        ("qiniu-kodo", {"is_private": False}, ["public"]),
        ("qiniu-kodo", {}, []),
        ("qiniu-kodo", {"is_private": "false"}, []),
        ("local", {}, ["private", "public"]),
    ],
)
async def test_effective_driver_upload_visibilities(driver, options, expected):
    resolver = object.__new__(StorageConfigResolver)
    resolver.resolve_context = AsyncMock(
        return_value=(
            "custom",
            StorageConfig(driver=driver, root_path="fixture", options=options),
            True,
        )
    )

    assert await resolver.get_upload_visibilities(42) == (driver, expected)
    resolver.resolve_context.assert_awaited_once_with(42)
