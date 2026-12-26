# 企业后台视觉任务

`BusinessVisionService` (`backend/app/ai/business_vision.py`) 为后台业务提供非会话式单图识别入口：

```python
service = BusinessVisionService(db, tenant_id)
response = await service.analyze(
    model_id=model_id,
    image_bytes=thumbnail_bytes,
    mime_type="image/jpeg",
    prompt="识别图片中的状态",
    max_tokens=256,
)
text = response.message.content
```

业务层只传本地缩略图字节，不传 URL、供应商、凭据、工具或附件对象。服务仅接受一张 JPEG、PNG 或 WebP，先解码验证并限制为 5 MiB、4096×4096，再去除元数据重新编码。图片以 data URL 作为真正的多模态图片部分发送，不会降级成文字占位。

模型必须是启用的视觉 `chat` 模型，供应商和企业可用 API Key 也必须启用；企业必须有启用的套餐并允许 `ai_enabled`。`list_authorized_vision_models()` 或 `get_vision_model_options()` 可用于业务预检，后者在没有可用模型时返回 `available: false` 与 `no_authorized_vision_model`。

调用复用 AIGateway 的企业限流、配额、计量和审计，使用 `INTERNAL_TOOL`。本入口不做跨模型/跨供应商回退，不使用通用结果缓存，也不创建 Agent、会话、记忆或工具调用。审计请求和响应只保留安全元信息，不写入图片、提示词、附件、隐私或模型原文。

测试使用假的网关和数据库对象，不发送真实模型请求，也不读取客户图片。
