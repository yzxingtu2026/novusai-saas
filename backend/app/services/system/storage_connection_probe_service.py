"""Test storage using a synthetic object and verify its removal."""

from __future__ import annotations

import io
import secrets
from typing import Any

from app.core.egress_url_policy import request_public_http
from app.core.i18n import _
from app.core.logging import get_storage_logger
from app.core.response import build_inline_error_result
from app.exceptions import StorageConfigError, StorageError
from app.services.common.attachment_upload_io import finish_upload_io
from app.storage import storage_manager
from app.storage.base import StorageConfig

_logger = get_storage_logger()
_CONTENT = b"NovusAI storage connection test"
_QINIU_PROBE_MAX_BYTES = len(_CONTENT) + 1
_CONFIGURATION_MESSAGES = {
    "qiniu_base_url_required": "config.storage.qiniu_base_url_required",
    "qiniu_s3_base_url": "config.storage.qiniu_s3_base_url",
    "qiniu_cname_base_url": "config.storage.qiniu_cname_base_url",
    "qiniu_origin_unavailable": "config.storage.qiniu_origin_unavailable",
    "qiniu_invalid_visibility": "config.storage.qiniu_invalid_visibility",
}


class StorageConnectionProbeService:
    @staticmethod
    async def test(
        *, driver: str, root_path: str, base_url: str, options: dict[str, Any]
    ) -> dict[str, Any]:
        stage = "configuration"
        try:
            config = StorageConfig(
                driver=driver,
                root_path=root_path or options.get("bucket", "test"),
                base_url=base_url or None,
                options=options,
            )
            storage = storage_manager.get_driver(config)
            visibility = storage.get_probe_visibility()
            key = f".novusai-test/{secrets.token_hex(16)}.txt"
            uploaded = False

            async def upload() -> None:
                nonlocal uploaded
                await storage.put(
                    key,
                    io.BytesIO(_CONTENT),
                    mime_type="text/plain",
                    visibility=visibility,
                )
                uploaded = True

            async def cleanup() -> None:
                removed = await storage.delete(key)
                still_exists = await storage.exists(key)
                if type(removed) is not bool or still_exists is not False:
                    raise StorageError()

            async def verify_download() -> None:
                # Qiniu's storage.get buffers an unbounded response. Build the
                # same signed URL used by normal downloads, then fetch it via
                # the shared DNS-pinned, TLS-host-checked egress policy.
                url = await storage.get_url(key, visibility=visibility)
                response = await request_public_http(
                    "GET",
                    url,
                    timeout=5.0,
                    deadline_seconds=8.0,
                    max_response_bytes=_QINIU_PROBE_MAX_BYTES,
                )
                if response.status_code != 200 or response.content != _CONTENT:
                    raise StorageError()

            try:
                stage = "upload"
                await finish_upload_io(upload())
                stage = "verify_upload"
                if await finish_upload_io(storage.exists(key)) is not True:
                    return build_inline_error_result(
                        fallback_message=_("config.storage.test_file_not_found")
                    )
                if driver == "qiniu-kodo":
                    stage = "verify_download"
                    await finish_upload_io(verify_download())
            finally:
                if uploaded:
                    try:
                        await finish_upload_io(cleanup())
                    except Exception:
                        stage = "cleanup"
                        raise
        except Exception as exc:
            _logger.warning(
                "Storage connection probe failed at {} ({})", stage, type(exc).__name__
            )
            if stage == "cleanup":
                message_key = "config.storage.test_cleanup_failed"
            elif isinstance(exc, StorageConfigError):
                details = exc.data if isinstance(exc.data, dict) else {}
                message_key = _CONFIGURATION_MESSAGES.get(
                    str(details.get("reason")), "config.storage.test_invalid_config"
                )
            else:
                message_key = "config.storage.test_connection_failed"
            return build_inline_error_result(
                fallback_message=_(message_key), expose_detail=False
            )

        return {"success": True}
