"""中文: AI 测试模块分类标记。

EN: AI test module classification marker.

Test type: structural / behavioral
Scope: Existing AI tests in this module; no real-dialogue smoke acceptance is claimed.
"""

from base64 import b64encode
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.ai.utils import chat_attachment_media as media
from app.services.tenant.attachment_download_service import AttachmentDownloadService


def test_attachment_id_from_image_url_parses_preview_path() -> None:
    aid, token = media._attachment_id_from_url(
        "/api/public/attachments/12/image?token=jwt-token&exp=1&sign=abc",
    )

    assert aid == 12
    assert token == "jwt-token"


@pytest.mark.asyncio
async def test_resolve_image_url_for_llm_accepts_attachment_id_hint_without_url() -> (
    None
):
    db = MagicMock()

    with patch.object(
        media,
        "_read_attachment_bytes_via_db",
        new=AsyncMock(return_value=(b"jpg-bytes", "image/jpeg")),
    ) as read_mock:
        result = await media.resolve_image_url_for_llm(
            "",
            "image/jpeg",
            db=db,
            tenant_id=9,
            attachment_id="18",
        )

    assert result == "data:image/jpeg;base64,anBnLWJ5dGVz"
    assert read_mock.await_args.args[:4] == (db, 9, 18, None)


@pytest.mark.behavioral
@pytest.mark.parametrize("ticket", ["image", "inline_access", "stored_access"])
async def test_signed_private_chat_image_reads_the_authorized_local_bytes(
    monkeypatch, ticket
) -> None:
    image = b"fixture image bytes"
    attachment = SimpleNamespace(
        id=42,
        tenant_id=7,
        visibility="private",
        size=len(image),
        path="owner/fixture.png",
        mime_type="image/png",
    )
    db = AsyncMock()
    signing_service = AttachmentDownloadService(db, tenant_id=attachment.tenant_id)
    if ticket == "image":
        url = signing_service.build_preview_url(attachment.id, 7, "private")
    elif ticket == "inline_access":
        token = signing_service.create_access_token(
            attachment, expires=300, preview=True
        )
        url = signing_service._build_public_access_url(
            attachment.id, token, preview=True
        )
    else:
        url = signing_service.build_client_access_url(attachment.id, 7, "private")

    async def load_fixture(self, attachment_id):
        assert self.tenant_id == attachment.tenant_id
        assert attachment_id == attachment.id
        return attachment

    driver = SimpleNamespace(get=AsyncMock(return_value=BytesIO(image)))
    monkeypatch.setattr(AttachmentDownloadService, "get_attachment", load_fixture)
    monkeypatch.setattr(
        AttachmentDownloadService, "_resolve_storage_config_for_attachment", AsyncMock()
    )
    monkeypatch.setattr(media.storage_manager, "get_driver", lambda _config: driver)
    fallback = AsyncMock(side_effect=AssertionError("Expected authorized local read"))
    monkeypatch.setattr(media, "_retrieve_remote_image_bytes", fallback)

    result = await media.resolve_image_url_for_llm(
        url, "image/png", db=db, tenant_id=7, attachment_id=attachment.id
    )

    assert result == "data:image/png;base64," + b64encode(image).decode("ascii")
    driver.get.assert_awaited_once_with(attachment.path)
    fallback.assert_not_awaited()
