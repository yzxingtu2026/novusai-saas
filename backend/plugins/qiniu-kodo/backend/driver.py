"""Qiniu Kodo Storage Driver / 说明

New plugin-based driver using qiniu SDK.
Supports imageView2 native image processing."""

from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import tempfile
from base64 import urlsafe_b64encode
from datetime import datetime, timezone
from typing import TYPE_CHECKING, BinaryIO
from urllib.parse import quote, urlparse

import anyio
import httpx

from app.core.egress_url_policy import EgressPolicyError, resolve_public_http
from app.core.i18n import _
from app.core.logging import suppress_library_logging
from app.exceptions import StorageConfigError, StorageError, StorageNotFoundError
from app.storage.base import (
    FileInfo,
    StorageConfig,
    StorageDriver,
    StorageVisibility,
    UploadResult,
)
from app.storage.qiniu_download_domain import (
    qiniu_download_url_error,
    uses_qiniu_managed_origin,
)
from app.storage.qiniu_origin import discover_qiniu_origin

if TYPE_CHECKING:
    from app.utils.image import ImageProcessParams

try:
    import qiniu
    from qiniu.services.storage.uploaders import ResumeUploaderV1
except ModuleNotFoundError:
    qiniu = None
    ResumeUploaderV1 = None


_MANAGED_ORIGIN_MAX_TTL = 300


def _require_qiniu_sdk():
    """Ensure optional qiniu SDK is available before runtime use. / 说明"""
    if qiniu is None:
        raise StorageConfigError(
            message=(
                _(
                    "Qiniu Kodo SDK is not installed. "
                    "Install dependency: pip install qiniu"
                )
            ),
        )
    return qiniu


class KodoStorageDriver(StorageDriver):
    """Qiniu Kodo object storage driver / 说明"""

    name = "qiniu-kodo"
    display_name = "storage.driver.qiniu_kodo"
    config_schema = {
        "type": "object",
        "properties": {
            "root_path": {
                "type": "string",
                "title": "plugin.qiniu-kodo.config.bucket",
            },
            "base_url": {
                "type": "string",
                "title": "plugin.qiniu-kodo.config.base_url",
            },
            "access_key": {
                "type": "string",
                "title": "plugin.qiniu-kodo.config.access_key",
                "x-encrypted": True,
            },
            "secret_key": {
                "type": "string",
                "title": "plugin.qiniu-kodo.config.secret_key",
                "x-encrypted": True,
            },
            "prefix": {
                "type": "string",
                "title": "plugin.qiniu-kodo.config.prefix",
            },
            "is_private": {
                "type": "boolean",
                "title": "plugin.qiniu-kodo.config.is_private",
                "default": False,
            },
            "upload_url": {
                "type": "string",
                "title": "plugin.qiniu-kodo.config.upload_url",
                "description": "HTTPS Qiniu upload endpoint for browser direct uploads",
            },
        },
        "required": ["root_path", "access_key", "secret_key"],
    }

    MAX_PROCESS_SIZE = 20 * 1024 * 1024  # 20MB / 图像处理上限约 20MB

    @classmethod
    def get_supported_visibilities(cls, config: StorageConfig) -> tuple[str, ...]:
        if not isinstance(config.options, dict):
            return ()
        is_private = config.options.get("is_private")
        if is_private is True:
            return (StorageVisibility.PRIVATE.value,)
        if is_private is False:
            return (StorageVisibility.PUBLIC.value,)
        return ()

    def __init__(self, config: StorageConfig):
        super().__init__(config)
        sdk = _require_qiniu_sdk()
        options = config.options or {}
        is_private = options.get("is_private")
        if not isinstance(is_private, bool):
            raise StorageConfigError(
                message=_("config.storage.qiniu_invalid_visibility"),
                data={"reason": "qiniu_invalid_visibility"},
            )
        self.bucket_name = config.root_path or options.get("bucket")
        ak = options.get("access_key")
        sk = options.get("secret_key")
        missing = []
        if not isinstance(self.bucket_name, str) or not self.bucket_name.strip():
            missing.append("bucket/root_path")
        if not isinstance(ak, str) or ak.strip() in ("", "****"):
            missing.append("access_key")
        if not isinstance(sk, str) or sk.strip() in ("", "****"):
            missing.append("secret_key")
        if missing:
            raise StorageConfigError(
                message=f"Qiniu Kodo missing required config: {', '.join(missing)}",
            )
        self.auth = sdk.Auth(ak, sk)
        self.base_url = config.base_url.rstrip("/") if config.base_url else None
        self.prefix = options.get("prefix", "").strip("/")
        self.is_private = is_private
        self._use_managed_origin = uses_qiniu_managed_origin(
            config.base_url, is_private=is_private
        )
        self._managed_origin: str | None = None
        self.bucket_manager = sdk.BucketManager(self.auth, preferred_scheme="https")

    def _key(self, path: str) -> str:
        clean = path.lstrip("/")
        return f"{self.prefix}/{clean}" if self.prefix else clean

    def get_probe_visibility(self) -> StorageVisibility:
        return (
            StorageVisibility.PRIVATE if self.is_private else StorageVisibility.PUBLIC
        )

    def _validate_visibility(self, visibility: StorageVisibility) -> None:
        if visibility == self.get_probe_visibility():
            return
        message_key = (
            "config.storage.qiniu_private_bucket_required"
            if visibility == StorageVisibility.PRIVATE
            else "config.storage.qiniu_public_bucket_required"
        )
        raise StorageConfigError(
            message=_(message_key),
            status_code=422,
            data={"reason": "qiniu_visibility_conflict"},
        )

    async def put(
        self,
        path: str,
        content: BinaryIO,
        mime_type: str | None = None,
        visibility: StorageVisibility = StorageVisibility.PRIVATE,
        metadata: dict | None = None,
    ) -> UploadResult:
        self._validate_visibility(visibility)
        await self._download_base_url()
        key = self._key(path)
        final_mime_type = (
            mime_type or mimetypes.guess_type(path)[0] or "application/octet-stream"
        )

        def _upload() -> tuple[int, str]:
            size = 0
            hasher = hashlib.sha256()
            with tempfile.TemporaryFile() as tmp:
                while True:
                    chunk = content.read(8192)
                    if not chunk:
                        break
                    tmp.write(chunk)
                    hasher.update(chunk)
                    size += len(chunk)
                tmp.seek(0)
                file_hash = hasher.hexdigest()
                token = self.auth.upload_token(self.bucket_name, key, 3600)
                upload_params = {f"x:{k}": str(v) for k, v in (metadata or {}).items()}
                upload_params["x:visibility"] = visibility.value
                try:
                    uploader = ResumeUploaderV1(
                        self.bucket_name, preferred_scheme="https"
                    )
                    _payload, info = uploader.upload(
                        key=key,
                        data=tmp,
                        file_name=path.rsplit("/", 1)[-1],
                        data_size=size,
                        custom_vars=upload_params,
                        mime_type=final_mime_type,
                        up_token=token,
                    )
                except Exception:
                    raise StorageError(
                        message=_("config.storage.qiniu_upload_failed")
                    ) from None
            if info.status_code != 200:
                raise StorageError(
                    message=_("config.storage.qiniu_upload_failed"),
                    data={"provider_status": info.status_code},
                )
            return size, file_hash

        size, file_hash = await anyio.to_thread.run_sync(_upload)
        self.logger.debug("put {} ({} bytes)", path, size)
        return UploadResult(
            path=path,
            url=await self.get_url(path, visibility=visibility),
            size=size,
            hash=file_hash,
            mime_type=final_mime_type,
            driver=self.name,
        )

    async def create_direct_upload_form(
        self,
        path: str,
        *,
        size: int,
        mime_type: str | None = None,
        expires_in: int = 600,
        metadata: dict | None = None,
    ) -> dict:
        """Create a short lived browser form for a single immutable object."""
        if size <= 0:
            raise StorageError(data={"reason": "invalid_upload_size"})
        key = self._key(path)
        ttl = max(60, min(int(expires_in), 900))
        final_mime_type = (
            mime_type or mimetypes.guess_type(path)[0] or "application/octet-stream"
        )

        def _token() -> str:
            return self.auth.upload_token(
                self.bucket_name,
                key,
                ttl,
                {"mimeLimit": final_mime_type, "fsizeLimit": size, "insertOnly": 1},
            )

        token = await anyio.to_thread.run_sync(_token)
        upload_url = str(
            (self.config.options or {}).get("upload_url") or "https://upload.qiniup.com"
        ).rstrip("/")
        parsed_upload_url = urlparse(upload_url)
        if (
            parsed_upload_url.scheme != "https"
            or not parsed_upload_url.hostname
            or not any(
                parsed_upload_url.hostname.lower() == suffix
                or parsed_upload_url.hostname.lower().endswith(f".{suffix}")
                for suffix in ("qiniup.com", "qiniu.com", "qbox.me", "clouddn.com")
            )
        ):
            raise StorageConfigError(data={"reason": "qiniu_upload_endpoint_invalid"})
        fields = {
            "key": key,
            "token": token,
            "x:size": str(size),
            "x:visibility": self.get_probe_visibility().value,
            "mimeType": final_mime_type,
        }
        for name, value in (metadata or {}).items():
            fields[f"x:{name}"] = str(value)
        return {"upload_url": upload_url, "fields": fields, "expires_in": ttl}

    async def get(self, path: str, *, maximum_bytes: int | None = None) -> BinaryIO:
        stream = await self._read_object(path, maximum_bytes=maximum_bytes)
        if isinstance(stream, bool):
            raise StorageError()
        return stream

    async def _origin_info(self, path: str) -> tuple[int, str] | None:
        """Only an authenticated Kodo stat can confirm a missing or changed object."""
        key = self._key(path)

        def stat() -> tuple[int, str] | None:
            try:
                with suppress_library_logging("qiniu", "urllib3"):
                    payload, info = self.bucket_manager.stat(self.bucket_name, key)
                if (
                    info.exception is not None
                    or not isinstance(info.req_id, str)
                    or not info.req_id.strip()
                    or type(info.status_code) is not int
                    or not isinstance(info.text_body, str)
                    or len(info.text_body) > 65536
                ):
                    raise ValueError
                body = json.loads(info.text_body)
                if not isinstance(body, dict):
                    raise ValueError
                if (
                    info.status_code == 612
                    and payload is None
                    and isinstance(body.get("error"), str)
                    and body["error"].strip()
                ):
                    return None
                if info.status_code != 200 or body != payload or "error" in body:
                    raise ValueError
                if payload is None:
                    return None
                size, etag = payload["fsize"], payload["hash"]
                if (
                    type(size) is not int
                    or size < 0
                    or not isinstance(etag, str)
                    or not etag
                ):
                    raise ValueError
                return size, etag
            except Exception:
                raise StorageError(data={"reason": "qiniu_download_failed"}) from None

        return await anyio.to_thread.run_sync(stat)

    async def _check_origin(self, path: str, size: int, blocks: list[bytes]) -> bool:
        # ResumeUploaderV1 uses the native 4 MiB QETag. It identifies the
        # origin bytes, while SHA-256 still verifies the application digest.
        origin = await self._origin_info(path)
        if origin is None:
            return False
        if len(blocks) > 1:
            raw = (
                bytes([150])
                + hashlib.sha1(b"".join(blocks), usedforsecurity=False).digest()
            )
        else:
            raw = bytes([22]) + (
                blocks[0]
                if blocks
                else hashlib.sha1(b"", usedforsecurity=False).digest()
            )
        if origin != (size, urlsafe_b64encode(raw).decode("ascii")):
            # CDN may be stale in either direction. Never replace on disagreement.
            raise StorageError(data={"reason": "qiniu_download_failed"})
        return True

    async def verify_object(self, path: str, size: int, digest: str | None) -> bool:
        """Check bytes without buffering a large original or expanding the download limit."""
        result = await self._read_object(
            path, maximum_bytes=size, expected=(size, digest)
        )
        if not isinstance(result, bool):
            result.close()
            raise StorageError()
        return result

    async def _read_object(
        self,
        path: str,
        *,
        maximum_bytes: int | None,
        expected: tuple[int, str | None] | None = None,
    ) -> BinaryIO | bool:
        try:
            # 中文: 固定已验证的地址并保留原域名，探测额外限制时间和大小。
            # EN: Pin the validated address and preserve its TLS name, with tighter probe bounds.
            with (
                suppress_library_logging("httpx"),
                anyio.fail_after(
                    90 if expected else 10 if maximum_bytes is not None else None
                ),
            ):
                url = await self.get_url(
                    path, expires=300 if maximum_bytes is not None else 3600
                )
                original, pinned, host = await resolve_public_http(url)
                headers = {"Host": original.netloc.decode("ascii")}
                if maximum_bytes is not None:
                    headers["Accept-Encoding"] = "identity"
                async with (
                    httpx.AsyncClient(
                        timeout=30.0, follow_redirects=False, trust_env=False
                    ) as client,
                    client.stream(
                        "GET",
                        pinned,
                        headers=headers,
                        extensions={"sni_hostname": host},
                    ) as response,
                ):
                    if response.status_code == 404:
                        raise StorageNotFoundError()
                    response.raise_for_status()
                    if maximum_bytes is None:
                        return io.BytesIO(await response.aread())
                    if (
                        response.status_code != 200
                        or response.headers.get("content-encoding", "identity").lower()
                        != "identity"
                    ):
                        raise StorageError(data={"reason": "qiniu_download_failed"})
                    if expected is not None:
                        size, digest = expected
                        total = 0
                        sha = hashlib.sha256()
                        blocks: list[bytes] = []
                        async for chunk in response.aiter_bytes(
                            chunk_size=4 * 1024 * 1024
                        ):
                            total += len(chunk)
                            if total > size:
                                # Do not consume unbounded data or trust a CDN error document.
                                origin = await self._origin_info(path)
                                if origin is None or origin[0] != size:
                                    return False
                                raise StorageError(
                                    data={"reason": "qiniu_download_failed"}
                                )
                            sha.update(chunk)
                            blocks.append(
                                hashlib.sha1(chunk, usedforsecurity=False).digest()
                            )
                        if not await self._check_origin(path, total, blocks):
                            return False
                        return total == size and (
                            digest is None or sha.hexdigest() == digest
                        )
                    content_length = response.headers.get("content-length", "")
                    if (
                        content_length.strip().isdigit()
                        and int(content_length) > maximum_bytes
                    ):
                        raise StorageError(data={"reason": "qiniu_download_failed"})
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data) + len(chunk) > maximum_bytes:
                            raise StorageError(data={"reason": "qiniu_download_failed"})
                        data.extend(chunk)
                    return io.BytesIO(bytes(data))
        except (EgressPolicyError, httpx.HTTPError, httpx.InvalidURL, TimeoutError):
            raise StorageError(
                message=_("config.storage.qiniu_download_failed"),
                data={"reason": "qiniu_download_failed"},
            ) from None

    async def delete(self, path: str) -> bool:
        key = self._key(path)

        def _delete() -> bool:
            ret, info = self.bucket_manager.delete(self.bucket_name, key)
            if info.status_code == 612:
                return False
            if info.status_code != 200:
                raise StorageError(
                    message=f"Qiniu delete failed: status={info.status_code}",
                )
            return True

        result = await anyio.to_thread.run_sync(_delete)
        self.logger.debug("delete {}", path)
        return result

    async def exists(self, path: str) -> bool:
        return await self._origin_info(path) is not None

    async def _download_base_url(self) -> str:
        if self._use_managed_origin:
            if self._managed_origin is None:
                with suppress_library_logging("httpx"):
                    self._managed_origin = await discover_qiniu_origin(
                        self.auth.get_access_key(), self.bucket_name
                    )
            return self._managed_origin

        base_url = self.base_url or ""
        if reason := qiniu_download_url_error(base_url):
            raise StorageConfigError(
                message=_(f"config.storage.{reason}"),
                data={"reason": reason},
            )
        return base_url

    async def _download_url(
        self,
        path: str,
        expires: int,
        visibility: StorageVisibility | None,
        command: str = "",
    ) -> str:
        if visibility is not None:
            self._validate_visibility(visibility)
        base_url = await self._download_base_url()
        key = self._key(path)
        if self._use_managed_origin:
            key = quote(key, safe="/$&+,:;=@")
            expires = min(expires, _MANAGED_ORIGIN_MAX_TTL)

        url = f"{base_url}/{key}"
        if command:
            url = f"{url}?{command}"
        if self.is_private:
            return self.auth.private_download_url(url, expires=expires)
        return url

    async def get_url(
        self,
        path: str,
        expires: int = 3600,
        visibility: StorageVisibility | None = None,
    ) -> str:
        return await self._download_url(path, expires, visibility)

    def get_base_url(self) -> str:
        if self.is_private:
            return ""
        return super().get_base_url()

    async def get_info(self, path: str) -> FileInfo | None:
        key = self._key(path)

        def _stat() -> FileInfo | None:
            ret, info = self.bucket_manager.stat(self.bucket_name, key)
            if info.status_code != 200:
                return None
            size = ret.get("fsize", 0)
            mime = ret.get("mimeType", "application/octet-stream")
            put_time = ret.get("putTime", 0)
            last_modified = (
                datetime.fromtimestamp(put_time / 10000000, tz=timezone.utc)
                if put_time
                else datetime.now(timezone.utc)
            )
            return FileInfo(
                path=path,
                size=size,
                mime_type=mime,
                last_modified=last_modified,
                visibility=StorageVisibility.PRIVATE
                if self.is_private
                else StorageVisibility.PUBLIC,
                metadata={},
            )

        return await anyio.to_thread.run_sync(_stat)

    async def copy(self, source: str, destination: str) -> bool:
        src_key = self._key(source)
        dst_key = self._key(destination)

        def _copy() -> bool:
            ret, info = self.bucket_manager.copy(
                self.bucket_name,
                src_key,
                self.bucket_name,
                dst_key,
            )
            return info.status_code == 200

        result = await anyio.to_thread.run_sync(_copy)
        self.logger.debug("copy {} -> {}", source, destination)
        return result

    async def move(self, source: str, destination: str) -> bool:
        src_key = self._key(source)
        dst_key = self._key(destination)

        def _move() -> bool:
            ret, info = self.bucket_manager.move(
                self.bucket_name,
                src_key,
                self.bucket_name,
                dst_key,
            )
            return info.status_code == 200

        return await anyio.to_thread.run_sync(_move)

    # ========== Image Processing / 图片处理 ==========

    def _build_kodo_process_params(self, params: ImageProcessParams) -> str:
        """Build Kodo image processing URL suffix. / 说明

        Uses imageView2 for fit/fill/pad; imageMogr2 for crop (center crop)."""
        w = params.width or ""
        h = params.height or ""

        if params.mode == "crop":
            parts: list[str] = ["imageMogr2"]
            if w or h:
                parts.append(f"crop/{w}x{h}/gravity/Center")
            if params.quality and params.quality < 100:
                parts.append(f"quality/{params.quality}")
            if params.format:
                parts.append(f"format/{params.format}")
            return "/".join(parts)

        mode_map = {"fit": 2, "fill": 1, "pad": 2}
        mode = mode_map.get(params.mode, 2)
        parts = [f"imageView2/{mode}"]
        if params.width:
            parts.append(f"w/{params.width}")
        if params.height:
            parts.append(f"h/{params.height}")
        if params.quality and params.quality < 100:
            parts.append(f"q/{params.quality}")
        if params.format:
            parts.append(f"format/{params.format}")
        return "/".join(parts)

    async def get_image_url(
        self,
        path: str,
        params: ImageProcessParams,
        expires: int = 3600,
        visibility: StorageVisibility | None = None,
        source_size: int | None = None,
    ) -> str:
        if params.is_empty():
            return await self.get_url(path, expires=expires, visibility=visibility)

        size = source_size
        if size is None:
            info = await self.get_info(path)
            size = info.size if info else None
        if size is not None and size > self.MAX_PROCESS_SIZE:
            return await self.get_url(path, expires=expires, visibility=visibility)

        return await self._download_url(
            path, expires, visibility, self._build_kodo_process_params(params)
        )

    async def get_processed_image(
        self,
        path: str,
        params: ImageProcessParams,
    ) -> tuple[bytes, str] | None:
        if params.is_empty():
            return None
        from app.utils.image import ImageProcessor

        source = await self.get(path)
        return await ImageProcessor.process(source, params)

    def supports_native_image_processing(
        self,
        visibility: StorageVisibility | None = None,
    ) -> bool:
        _ = visibility
        return True
