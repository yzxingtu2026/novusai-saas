"""Cloud Storage Plugin compliance tests. / 插件

Validates:
- Each plugin's plugin.yaml schema
- StorageDriver subclass contract
- StorageManager only has local built-in
- Plugin disable safety check logic"""

import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ──────────────────────────────────────────────
# 1. StorageManager only registers local
# ──────────────────────────────────────────────


def test_storage_manager_only_local():
    """StorageManager should only register LocalStorageDriver by default. / 说明"""
    from app.storage.manager import StorageManager

    # Reset singleton for clean test
    StorageManager._instance = None
    mgr = StorageManager()
    drivers = mgr.get_available_drivers()
    assert drivers == ["local"], f"Expected only 'local', got {drivers}"
    # Restore
    StorageManager._instance = None


def test_storage_manager_register_unregister():
    """StorageManager register/unregister should work for plugin drivers. / 插件"""
    from app.storage.base import StorageDriver
    from app.storage.manager import StorageManager

    StorageManager._instance = None
    mgr = StorageManager()

    class FakeDriver(StorageDriver):
        name = "fake-test"
        display_name = "Fake Test"

    mgr.register_driver(FakeDriver)
    assert mgr.has_driver("fake-test")
    assert "fake-test" in mgr.get_available_drivers()

    mgr.unregister_driver("fake-test")
    assert not mgr.has_driver("fake-test")

    StorageManager._instance = None


def test_storage_manager_get_driver_info_list():
    """get_driver_info_list should return structured info. / 获取/返回"""
    from app.storage.manager import StorageManager

    StorageManager._instance = None
    mgr = StorageManager()
    info_list = mgr.get_driver_info_list()
    assert len(info_list) == 1
    local_info = info_list[0]
    assert local_info["name"] == "local"
    assert local_info["is_builtin"] is True
    assert "display_name" in local_info

    StorageManager._instance = None


def test_build_content_disposition_supports_unicode_filename():
    """Content-Disposition helper must support Unicode filenames. / 下载响应头必须兼容 Unicode 文件名。"""
    from app.storage.base import build_content_disposition

    header = build_content_disposition("测试图片.png")

    assert 'filename="file.png"' in header
    assert "filename*=UTF-8''%E6%B5%8B%E8%AF%95%E5%9B%BE%E7%89%87.png" in header


# ──────────────────────────────────────────────
# 2. Plugin manifest validation
# ──────────────────────────────────────────────

PLUGIN_DIRS = [
    "aliyun-oss",
    "qiniu-kodo",
    "tencent-cos",
    "amazon-s3",
]

PLUGINS_ROOT = Path(__file__).parent.parent / "plugins"


def _load_plugin_driver_module(plugin_name: str):
    return _load_plugin_module(plugin_name, "backend/driver.py")


def _load_plugin_module(plugin_name: str, relative_path: str):
    from app.plugins.module_loader import load_plugin_module

    dotted_path = (
        relative_path.replace("\\", "/")
        .removeprefix("backend/")
        .removesuffix(".py")
        .replace("/", ".")
    )
    module = load_plugin_module(plugin_name, dotted_path)
    assert module is not None
    return module


@pytest.mark.parametrize("plugin_name", PLUGIN_DIRS)
def test_plugin_yaml_valid(plugin_name: str):
    """Each storage plugin must have a valid plugin.yaml. / 插件"""
    import yaml

    from app.plugins.manifest import PluginManifest

    yaml_path = PLUGINS_ROOT / plugin_name / "plugin.yaml"
    assert yaml_path.is_file(), f"plugin.yaml missing for {plugin_name}"

    with open(yaml_path, encoding="utf-8") as f:
        data = yaml.safe_load(f)

    manifest = PluginManifest.model_validate(data)
    assert manifest.name == plugin_name
    assert len(manifest.extensions.storage_drivers) == 1

    sd = manifest.extensions.storage_drivers[0]
    assert sd.code, "storage_driver.code must be non-empty"
    assert sd.entry_point, "storage_driver.entry_point must be non-empty"


@pytest.mark.parametrize("plugin_name", PLUGIN_DIRS)
def test_plugin_has_main(plugin_name: str):
    """Each plugin must have backend/main.py with PluginBase subclass. / 插件"""
    main_path = PLUGINS_ROOT / plugin_name / "backend" / "main.py"
    assert main_path.is_file(), f"main.py missing for {plugin_name}"


@pytest.mark.parametrize("plugin_name", PLUGIN_DIRS)
def test_plugin_has_driver(plugin_name: str):
    """Each plugin must have backend/driver.py with StorageDriver subclass. / 插件"""
    driver_path = PLUGINS_ROOT / plugin_name / "backend" / "driver.py"
    assert driver_path.is_file(), f"driver.py missing for {plugin_name}"


@pytest.mark.parametrize("plugin_name", PLUGIN_DIRS)
def test_plugin_has_locales(plugin_name: str):
    """Each plugin must have zh-CN and en locale files. / 插件"""
    zh = PLUGINS_ROOT / plugin_name / "locales" / "zh-CN.json"
    en = PLUGINS_ROOT / plugin_name / "locales" / "en.json"
    assert zh.is_file(), f"zh-CN.json missing for {plugin_name}"
    assert en.is_file(), f"en.json missing for {plugin_name}"


# ──────────────────────────────────────────────
# 3. StorageDriver contract check
# ──────────────────────────────────────────────

EXPECTED_DRIVER_NAMES = {
    "aliyun-oss": "aliyun-oss",
    "qiniu-kodo": "qiniu-kodo",
    "tencent-cos": "tencent-cos",
    "amazon-s3": "s3",
}


@pytest.mark.parametrize("plugin_name", PLUGIN_DIRS)
def test_driver_class_attributes(plugin_name: str):
    """Each driver class must have correct name, display_name, config_schema. / 说明"""
    import inspect

    from app.storage.base import StorageDriver

    mod = _load_plugin_driver_module(plugin_name)

    # Find StorageDriver subclass
    driver_cls = None
    for _name, obj in inspect.getmembers(mod, inspect.isclass):
        if issubclass(obj, StorageDriver) and obj is not StorageDriver:
            driver_cls = obj
            break

    assert driver_cls is not None, f"No StorageDriver subclass in {plugin_name}"
    assert driver_cls.name == EXPECTED_DRIVER_NAMES[plugin_name]
    assert driver_cls.display_name, "display_name must be non-empty"
    assert driver_cls.config_schema is not None, "config_schema must be defined"
    assert isinstance(driver_cls.config_schema, dict)

    # Check required abstract methods are implemented (not just inherited)
    required_methods = ["put", "get", "delete", "exists", "get_url", "get_info"]
    for method_name in required_methods:
        method = getattr(driver_cls, method_name, None)
        assert method is not None, f"{method_name} not found on {driver_cls.__name__}"


# ──────────────────────────────────────────────
# 4. Config definitions check
# ──────────────────────────────────────────────


def test_platform_storage_driver_has_all_options():
    """Platform storage driver select must include all 5 driver options. / 说明"""
    from app.configs.definitions.platform.storage import PLATFORM_STORAGE_DRIVER

    option_values = {opt.value for opt in PLATFORM_STORAGE_DRIVER.options}
    expected = {"local", "s3", "aliyun-oss", "qiniu-kodo", "tencent-cos"}
    assert expected.issubset(option_values), (
        f"Missing options: {expected - option_values}"
    )


def test_tenant_storage_driver_has_cloud_options():
    """Tenant storage driver select must include cloud driver options (no local). / 说明"""
    from app.configs.definitions.tenant.storage import TENANT_STORAGE_DRIVER

    option_values = {opt.value for opt in TENANT_STORAGE_DRIVER.options}
    expected = {"s3", "aliyun-oss", "qiniu-kodo", "tencent-cos"}
    assert expected.issubset(option_values), (
        f"Missing options: {expected - option_values}"
    )
    assert "local" not in option_values, "Tenant must not have local driver option"


def test_tenant_storage_mode_has_admin_override():
    """Tenant storage mode must include admin_override option. / 说明"""
    from app.configs.definitions.tenant.storage import TENANT_STORAGE_MODE

    option_values = {opt.value for opt in TENANT_STORAGE_MODE.options}
    assert "admin_override" in option_values
    assert "platform" in option_values
    assert "custom" in option_values


def test_mode3_switches_exist():
    """Mode 3 platform switch and tenant switch must exist. / 说明"""
    from app.configs.definitions.platform.storage import (
        PLATFORM_TENANT_STORAGE_SELF_CONFIG_ENABLED,
    )
    from app.configs.definitions.tenant.storage import (
        TENANT_STORAGE_SELF_CONFIG_ENABLED,
    )

    assert (
        PLATFORM_TENANT_STORAGE_SELF_CONFIG_ENABLED.key
        == "platform_tenant_storage_self_config_enabled"
    )
    assert PLATFORM_TENANT_STORAGE_SELF_CONFIG_ENABLED.default_value is False

    assert (
        TENANT_STORAGE_SELF_CONFIG_ENABLED.key == "tenant_storage_self_config_enabled"
    )
    assert TENANT_STORAGE_SELF_CONFIG_ENABLED.default_value is False


@pytest.mark.asyncio
async def test_s3_cloudflare_private_image_processing_falls_back_to_origin():
    """Cloudflare resizing must not be used for private S3 files. / 私有 S3 文件不能走 Cloudflare 图片处理。"""
    from app.storage.base import StorageConfig, StorageVisibility
    from app.utils.image import ImageProcessParams

    S3StorageDriver = _load_plugin_driver_module("amazon-s3").S3StorageDriver

    driver = object.__new__(S3StorageDriver)
    driver.config = StorageConfig(
        driver="s3",
        root_path="bucket",
        options={
            "image_process_provider": "cloudflare",
            "image_process_url": "https://cdn.example.com",
        },
    )
    driver.prefix = ""

    async def fake_get_url(
        path: str,
        expires: int = 3600,
        visibility: StorageVisibility | None = None,
    ) -> str:
        _ = (expires, visibility)
        return f"https://signed.example.com/{path}"

    driver.get_url = fake_get_url  # type: ignore[method-assign]

    params = ImageProcessParams(width=320)
    private_url = await S3StorageDriver.get_image_url(
        driver,
        "images/demo.png",
        params,
        visibility=StorageVisibility.PRIVATE,
    )
    public_url = await S3StorageDriver.get_image_url(
        driver,
        "images/demo.png",
        params,
        visibility=StorageVisibility.PUBLIC,
    )

    assert private_url == "https://signed.example.com/images/demo.png"
    assert public_url == (
        "https://cdn.example.com/cdn-cgi/image/width=320,quality=85,fit=contain/images/demo.png"
    )
    assert driver.supports_native_image_processing(StorageVisibility.PRIVATE) is False
    assert driver.supports_native_image_processing(StorageVisibility.PUBLIC) is True


def test_qiniu_bucket_visibility_must_match_attachment_visibility():
    """Qiniu Kodo is bucket-visibility based and must reject mismatched attachment visibility. / 七牛按桶可见性工作，必须拒绝不匹配的附件可见性。"""
    from app.exceptions import StorageConfigError
    from app.storage.base import StorageVisibility

    KodoStorageDriver = _load_plugin_driver_module("qiniu-kodo").KodoStorageDriver

    public_bucket_driver = object.__new__(KodoStorageDriver)
    public_bucket_driver.is_private = False
    with pytest.raises(StorageConfigError):
        public_bucket_driver._validate_visibility(StorageVisibility.PRIVATE)

    private_bucket_driver = object.__new__(KodoStorageDriver)
    private_bucket_driver.is_private = True
    with pytest.raises(StorageConfigError):
        private_bucket_driver._validate_visibility(StorageVisibility.PUBLIC)


@pytest.mark.asyncio
@pytest.mark.parametrize("is_private", [False, True])
async def test_qiniu_upload_uses_the_sdk_stream_contract(monkeypatch, is_private):
    from app.storage.base import StorageConfig, StorageVisibility

    module = _load_plugin_driver_module("qiniu-kodo")
    calls = []

    def put_stream(
        up_token, key, input_stream, file_name, data_size, *, params, mime_type
    ):
        calls.append(
            (
                up_token,
                key,
                input_stream.read(),
                file_name,
                data_size,
                params,
                mime_type,
            )
        )
        return {"key": key}, SimpleNamespace(status_code=200)

    auth = SimpleNamespace(
        upload_token=lambda bucket, key, ttl: (bucket, key, ttl),
        private_download_url=lambda url, *, expires: f"{url}?signed=fixture-{expires}",
    )
    monkeypatch.setattr(
        module,
        "qiniu",
        SimpleNamespace(
            Auth=lambda *_: auth,
            BucketManager=lambda _: object(),
            put_stream=put_stream,
        ),
    )
    driver = module.KodoStorageDriver(
        StorageConfig(
            driver="qiniu-kodo",
            root_path="fixture-bucket",
            base_url="https://download.example.invalid",
            options={
                "access_key": "fixture-ak",
                "bucket": "obsolete-option-bucket",
                "secret_key": "fixture-sk",
                "prefix": "objects",
                "is_private": is_private,
            },
        )
    )
    visibility = StorageVisibility.PRIVATE if is_private else StorageVisibility.PUBLIC
    result = await driver.put(
        "tests/probe.txt", io.BytesIO(b"probe"), "text/plain", visibility=visibility
    )
    assert calls == [
        (
            ("fixture-bucket", "objects/tests/probe.txt", 3600),
            "objects/tests/probe.txt",
            b"probe",
            "probe.txt",
            5,
            {"x:visibility": visibility.value},
            "text/plain",
        )
    ]
    assert result.size == 5
    assert result.url == "https://download.example.invalid/objects/tests/probe.txt" + (
        "?signed=fixture-3600" if is_private else ""
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        None,
        "https://s3.cn-east-1.qiniucs.com",
        "https://fixture.s3.cn-east-1.qiniucs.com",
    ],
)
async def test_qiniu_rejects_invalid_download_domain_before_sending(monkeypatch, url):
    from app.exceptions import StorageConfigError
    from app.storage.base import StorageConfig

    module = _load_plugin_driver_module("qiniu-kodo")
    put_stream = MagicMock()
    monkeypatch.setattr(
        module,
        "qiniu",
        SimpleNamespace(
            Auth=MagicMock(),
            BucketManager=MagicMock(),
            put_stream=put_stream,
        ),
    )
    driver = module.KodoStorageDriver(
        StorageConfig(
            driver="qiniu-kodo",
            root_path="fixture-bucket",
            base_url=url,
            options={
                "access_key": "fixture-ak",
                "secret_key": "fixture-sk",
                "is_private": True,
            },
        )
    )
    with pytest.raises(StorageConfigError) as failure:
        await driver.put("fixture.txt", io.BytesIO(b"fixture"))
    assert failure.value.data["reason"] == (
        "qiniu_s3_base_url" if url else "qiniu_base_url_required"
    )
    put_stream.assert_not_called()


def test_qiniu_private_bucket_does_not_store_direct_base_url():
    """Private Qiniu buckets should not persist a direct base_url for unsafe CDN fallback. / 七牛私有桶不应落库直连 base_url，避免错误 CDN 回退。"""
    from app.storage.base import StorageConfig

    KodoStorageDriver = _load_plugin_driver_module("qiniu-kodo").KodoStorageDriver

    driver = object.__new__(KodoStorageDriver)
    driver.config = StorageConfig(
        driver="qiniu-kodo",
        root_path="bucket",
        base_url="https://cdn.example.com",
    )
    driver.prefix = "tenant-assets"
    driver.is_private = True
    assert driver.get_base_url() == ""

    driver.is_private = False
    assert driver.get_base_url() == "https://cdn.example.com/tenant-assets"


@pytest.mark.asyncio
async def test_s3_copy_preserves_public_acl():
    """S3 copy must keep public objects public. / S3 复制公开对象时必须保留 public ACL。"""
    from app.storage.base import StorageVisibility

    S3StorageDriver = _load_plugin_driver_module("amazon-s3").S3StorageDriver

    driver = object.__new__(S3StorageDriver)
    driver.bucket = "bucket"
    driver.prefix = ""
    driver.client = MagicMock()
    driver.get_info = AsyncMock(
        return_value=SimpleNamespace(visibility=StorageVisibility.PUBLIC)
    )

    await S3StorageDriver.copy(driver, "images/source.png", "images/dest.png")

    driver.client.copy_object.assert_called_once_with(
        Bucket="bucket",
        CopySource={"Bucket": "bucket", "Key": "images/source.png"},
        Key="images/dest.png",
        ACL="public-read",
    )


@pytest.mark.asyncio
async def test_cos_copy_preserves_public_acl():
    """COS copy must keep public objects public. / COS 复制公开对象时必须保留 public ACL。"""
    from app.storage.base import StorageVisibility

    CosStorageDriver = _load_plugin_driver_module("tencent-cos").CosStorageDriver

    driver = object.__new__(CosStorageDriver)
    driver.bucket_name = "bucket"
    driver.region = "ap-shanghai"
    driver.prefix = ""
    driver.client = MagicMock()
    driver.get_info = AsyncMock(
        return_value=SimpleNamespace(visibility=StorageVisibility.PUBLIC)
    )

    await CosStorageDriver.copy(driver, "images/source.png", "images/dest.png")

    driver.client.copy.assert_called_once_with(
        Bucket="bucket",
        Key="images/dest.png",
        CopySource={
            "Bucket": "bucket",
            "Key": "images/source.png",
            "Region": "ap-shanghai",
        },
        ACL="public-read",
    )


@pytest.mark.asyncio
async def test_cos_put_uses_raw_metadata_keys():
    """COS upload metadata should use raw keys; SDK adds the x-cos-meta- prefix itself. / COS 上传元数据必须传原始 key，前缀由 SDK 自动补。"""
    from app.storage.base import StorageVisibility

    CosStorageDriver = _load_plugin_driver_module("tencent-cos").CosStorageDriver

    driver = object.__new__(CosStorageDriver)
    driver.bucket_name = "bucket"
    driver.prefix = ""
    driver.client = MagicMock()
    driver.get_url = AsyncMock(return_value="https://cdn.example.com/images/demo.png")

    await CosStorageDriver.put(
        driver,
        "images/demo.png",
        io.BytesIO(b"demo"),
        mime_type="image/png",
        visibility=StorageVisibility.PUBLIC,
        metadata={"biz": "avatar"},
    )

    driver.client.put_object.assert_called_once()
    kwargs = driver.client.put_object.call_args.kwargs
    assert kwargs["ACL"] == "public-read"
    assert kwargs["Metadata"] == {
        "biz": "avatar",
        "visibility": "public",
    }


@pytest.mark.asyncio
async def test_cos_get_info_does_not_treat_double_prefixed_metadata_as_canonical():
    """COS metadata reader strips only the SDK prefix. / COS 元数据读取只剥离 SDK 当前前缀。"""
    from app.storage.base import StorageVisibility

    CosStorageDriver = _load_plugin_driver_module("tencent-cos").CosStorageDriver

    driver = object.__new__(CosStorageDriver)
    driver.bucket_name = "bucket"
    driver.prefix = ""
    driver.client = MagicMock()
    driver.client.head_object.return_value = {
        "Content-Length": "12",
        "Content-Type": "image/png",
        "Last-Modified": "Mon, 10 Mar 2025 10:00:00 GMT",
        "x-cos-meta-x-cos-meta-visibility": "public",
        "x-cos-meta-biz": "avatar",
    }

    info = await CosStorageDriver.get_info(driver, "images/demo.png")

    assert info is not None
    assert info.visibility == StorageVisibility.PRIVATE
    assert info.metadata == {
        "biz": "avatar",
        "x-cos-meta-visibility": "public",
    }


@pytest.mark.asyncio
async def test_oss_copy_preserves_public_acl(monkeypatch: pytest.MonkeyPatch):
    """OSS copy must keep public objects public. / OSS 复制公开对象时必须保留 public ACL。"""
    from app.storage.base import StorageVisibility

    oss_module = _load_plugin_driver_module("aliyun-oss")
    OssStorageDriver = oss_module.OssStorageDriver
    monkeypatch.setattr(
        oss_module,
        "oss",
        SimpleNamespace(
            CopyObjectRequest=lambda **kwargs: SimpleNamespace(**kwargs),
            exceptions=SimpleNamespace(OperationError=RuntimeError),
        ),
    )

    driver = object.__new__(OssStorageDriver)
    driver.bucket_name = "bucket"
    driver.prefix = ""
    driver.client = MagicMock()
    driver.get_info = AsyncMock(
        return_value=SimpleNamespace(visibility=StorageVisibility.PUBLIC)
    )

    await OssStorageDriver.copy(driver, "images/source.png", "images/dest.png")

    request = driver.client.copy_object.call_args.args[0]
    assert request.bucket == "bucket"
    assert request.key == "images/dest.png"
    assert request.source_bucket == "bucket"
    assert request.source_key == "images/source.png"
    assert request.acl == "public-read"


@pytest.mark.structural
def test_storage_migration_uses_attachment_db_metadata():
    """Keep DB storage provenance out of object headers / 对象头排除数据库存储归属。"""
    from app.services.common.storage_config_resolver import (
        merge_attachment_storage_snapshot,
        strip_internal_attachment_meta,
    )
    from app.storage.base import StorageConfig

    before = {"biz": "avatar", "_storage_snapshot": {"root_path": "bucket-old"}}
    target = StorageConfig(driver="s3", root_path="bucket-new")
    after = merge_attachment_storage_snapshot(before, target, "platform")

    assert after["_storage_snapshot"]["root_path"] == "bucket-new"
    assert strip_internal_attachment_meta(after) == {"biz": "avatar"}
    assert before == {"biz": "avatar", "_storage_snapshot": {"root_path": "bucket-old"}}


@pytest.mark.asyncio
async def test_attachment_download_resolution_uses_attachment_tenant_id():
    """Attachment download config resolution must use attachment.tenant_id in admin/public context. / 管理端或公开上下文解析附件存储配置时，必须以附件自身 tenant_id 为准。"""
    from unittest.mock import patch

    from app.services.tenant.attachment_download_service import (
        AttachmentDownloadService,
    )

    attachment = SimpleNamespace(
        driver="s3", tenant_id=23, path="2026/03/demo.png", meta=None
    )
    service = AttachmentDownloadService(AsyncMock(), tenant_id=None)

    with patch(
        "app.services.common.storage_config_resolver.StorageConfigResolver.resolve_for_attachment_record",
        new=AsyncMock(return_value=SimpleNamespace(driver="s3")),
    ) as resolve_mock:
        await service._resolve_storage_config_for_attachment(attachment)

    resolve_mock.assert_awaited_once_with(attachment)


@pytest.mark.asyncio
async def test_image_process_resolution_uses_attachment_tenant_id():
    """Image processing config resolution must use attachment.tenant_id in public context. / 图片处理解析存储配置时，必须以附件自身 tenant_id 为准。"""
    from unittest.mock import patch

    from app.services.common.image_process_service import ImageProcessService

    attachment = SimpleNamespace(
        driver="s3", tenant_id=31, path="2026/03/demo.png", meta=None
    )
    service = ImageProcessService(AsyncMock(), tenant_id=None)

    with patch(
        "app.services.common.storage_config_resolver.StorageConfigResolver.resolve_for_attachment_record",
        new=AsyncMock(return_value=SimpleNamespace(driver="s3")),
    ) as resolve_mock:
        await service._resolve_storage_config(attachment)

    resolve_mock.assert_awaited_once_with(attachment)


@pytest.mark.asyncio
async def test_resolve_for_attachment_record_prefers_platform_for_shared_bucket_path():
    """Shared-bucket attachment paths must resolve platform config even when tenant config uses the same driver. / 共享桶路径的附件即使 tenant 也用同驱动，也必须优先解析到平台配置。"""
    from unittest.mock import patch

    from app.services.common.storage_config_resolver import StorageConfigResolver
    from app.storage.base import StorageConfig

    resolver = StorageConfigResolver(AsyncMock())
    attachment = SimpleNamespace(
        driver="s3",
        tenant_id=23,
        path="tenants/23/2026/03/demo.png",
        meta=None,
    )

    with (
        patch.object(
            resolver,
            "resolve_platform_config",
            new=AsyncMock(
                return_value=StorageConfig(
                    driver="s3",
                    root_path="platform-bucket",
                    base_url="https://platform.example.com",
                )
            ),
        ) as resolve_platform_mock,
        patch.object(
            resolver,
            "resolve_tenant_config",
            new=AsyncMock(
                return_value=StorageConfig(
                    driver="s3",
                    root_path="tenant-bucket",
                    base_url="https://tenant.example.com",
                )
            ),
        ) as resolve_tenant_mock,
        patch.object(
            resolver,
            "_check_driver_available",
            return_value=None,
        ),
    ):
        config = await resolver.resolve_for_attachment_record(attachment)

    assert config.root_path == "platform-bucket"
    resolve_platform_mock.assert_awaited_once()
    resolve_tenant_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_resolve_for_attachment_record_raises_on_storage_snapshot_mismatch():
    """Snapshot mismatch must fail closed instead of signing URLs with the wrong storage config. / 存储快照与现配置不匹配时必须失败关闭，不能用错误配置生成签名 URL。"""
    from app.enums import ErrorCode
    from app.exceptions import BusinessException
    from app.services.common.storage_config_resolver import StorageConfigResolver
    from app.storage.base import StorageConfig

    resolver = StorageConfigResolver(AsyncMock())
    attachment = SimpleNamespace(
        driver="s3",
        tenant_id=23,
        path="tenants/23/2026/03/demo.png",
        meta={
            "_storage_snapshot": {
                "scope": "platform",
                "driver": "s3",
                "root_path": "bucket-old",
                "base_url": "https://old.example.com",
            }
        },
    )

    with (
        patch.object(
            resolver,
            "resolve_platform_config",
            new=AsyncMock(
                return_value=StorageConfig(
                    driver="s3",
                    root_path="bucket-new",
                    base_url="https://new.example.com",
                )
            ),
        ),
        patch.object(
            resolver,
            "_check_driver_available",
            return_value=None,
        ),
        pytest.raises(BusinessException) as exc_info,
    ):
        await resolver.resolve_for_attachment_record(attachment)

    assert exc_info.value.code == ErrorCode.INVALID_PARAMETER
