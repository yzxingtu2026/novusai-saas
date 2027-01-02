# 企业后台视觉任务

`BusinessVisionService` 供后台任务识别一张本地缩略图。

```python
from app.ai.business_vision import BusinessVisionService

service = BusinessVisionService(db, tenant_id)
options = await service.get_vision_model_options()
if options["available"]:
    response = await service.analyze(
        model_id=model_id,
        image_bytes=thumbnail_bytes,
        mime_type="image/jpeg",
        prompt="识别图片中的状态",
        max_tokens=256,
        deep_thinking=False,
        # 定时任务必须成对提供；manual / automatic 只用于安全审计元数据。
        job_id=42,
        trigger="manual",
    )
    text = response.message.content
```

## 资格与事务

- 只接受有效企业 ID。企业须启用、未删除、未过期，并关联有效套餐。按现有 `QuotaService` 读取 `ai_enabled`，企业覆盖优先于套餐，有效套餐未设置时沿用 AI 服务的默认值。已有上下文的企业 ID 必须与入参一致。
- 只列出启用的视觉 `chat` 模型和启用的 OpenAI 兼容供应商。按现有密钥仓库选择可用的本企业密钥，其次为平台全局共享密钥，排除管理端、其他企业、已过期和已耗尽的密钥。模型配置中的 `authorized_tenant_ids` 或 `tenant_ids` 只可进一步缩小范围。配置时必须为正整数数组，两者同时存在须表达同一集合。空数组、显式空值、字符串、布尔值或其他异常配置均不授权。
- `list_authorized_vision_models()` 返回选项列表。无可用选项时 `get_vision_model_options()` 返回 `available: false` 和 `no_authorized_vision_model`。预检复用已占用的连接，不提交或刷新调用方的待写改动。执行时会重新检查权限，以已提交的配置为准。
- `analyze` 使用同一数据库引擎的独立会话，提交用量和审计，不提交调用方事务。网关用量结算不提前提交调用方事务；响应后的 TPM 校正失败不会截断日/月配额结算、成功审计和密钥计次。长耗时任务应先结束业务事务，避免占用连接等待模型返回。任务持久化、重试和结果的业务校验由调用方负责。

## 业务视觉的深度思考

`analyze` 的 `deep_thinking` 只接受布尔值，默认关闭。模型选项的 `supports_deep_thinking` 和请求发送前的检查使用同一策略。只有以下官方 Chat Completions 地址和型号组合支持该开关。

- 百炼支持 `dashscope.aliyuncs.com` 或 `llm-*.区域.maas.aliyuncs.com` 的 HTTPS `/compatible-mode/v1` 和允许的千问型号，服务端发送 `enable_thinking=true/false`。
- 火山方舟支持 `https://ark.cn-beijing.volces.com/api/v3`，可带一个尾斜线。型号须精确匹配 `doubao-seed-2-1-lite-260915`、`doubao-seed-2-2-turbo-261215`、`deepseek-v4-1-flash-260910`、`deepseek-v4-1-flash-261017` 或 `deepseek-v4-1-flash-economy-261017`。省略参数或传入 `False` 时发送 `thinking.type=disabled`，传入 `True` 时发送 `thinking.type=enabled`。

外部 `extra_body`、模型配置和普通聊天参数不能覆盖这些字段。在不支持的地址、型号或 Responses 协议上显式开启时，服务会在出网前拒绝请求。普通聊天和流式调用不受影响。

## 输入、输出和计量

### 发起人和审计归属

- 传入任务时，`job_id` 必须为正整数，`trigger` 只能为 `manual` 或 `automatic`。两项一起提供，调用前重新核验 `data_permission_ctx` 中的企业与管理员。原有不带批次的系统调用可以不提供身份。
- 计费归属以本次调用的企业为准。自动任务标明系统自动和启用人。账号与任务元数据只用于审计，不发给供应商。
- 列表和详情通过原权限返回 `vision`，只含批次、触发方式、调用结果和计量可信度。视觉详情不返回原始请求或响应。历史 `task=business_vision`、`internal=true`、`call_type=internal_tool` 记录缺少身份时标明未记录，不推测调用人。
- 取消表示调用中断，不能推断发生在哪一环。没有真实用量时费用和用量均显示未知。收到无效响应时保留实际计量。调用结果不代表业务已经采纳。

仅接受单帧 JPEG、PNG 或 WebP。校验格式、解码和尺寸后按 EXIF 方向转正、剥离元数据并重新编码。宽高各不超过 4096 像素，原图与重编码结果均不得超过 5 MiB 或模型更低的限制。提示最多 4000 字符，输出上限为 1 至 16384 个 token，进一步受模型设置约束。

服务不接收文件地址、工具或凭据。调用真实的 Chat Completions 或 Responses 协议前，会核对请求中有原提示和唯一的内嵌图片。图片缺失或被替换就终止调用。仅接受有效的助手文本，拒绝空白、工具调用和截断结果。调用方只取得文本和必要的计量信息，不会取到原始响应、推理内容或附件。

调用使用网关的 `INTERNAL_TOOL`，不创建会话、Agent、记忆或工具，不使用通用结果缓存，不自动重试或跨模型、供应商回退。成功取供应商用量，缺失时沿用网关文本估算并标记 `estimated`，估算值不含图片的实际 token 开销。收到不合规输出仍按已返回的用量计量，并以 `BusinessVisionInvalidResponse`（`ProviderError` 子类）区分协议错误。上游失败或请求取消且没有用量时，归还预扣的 token 并保留本次请求频率记录；多条硬配额规则中后续检查失败或取消时，会在限时取消屏蔽范围内回滚此前成功的预扣。

发送前和提交审计队列前均限制日志内容，保留租户、模型、供应商、格式、长度、用量、状态和耗时等元信息。失败审计不写入上游错误正文。业务调用方也应避免将图片、原提示、模型文本或完整异常写入日志和队列。

## 并发与结算

后台视觉、普通非流式网关对话、向量与图像生成使用同一密钥准入。有限次数密钥在请求前按数据库行加锁，重新检查归属、可用性、到期时间与剩余次数。成功时在网关事务内原子累加，不提前提交。失败时释放本次锁再切换密钥。不限次数的调用在发送前不锁行，返回后仍原子计次。独立流式回调和 Agent 对话执行器不在本次并发验证范围内。

RPM 与 TPM 为 0 表示不限制。预检中断归还已确认的预留。预检通过后的失败请求保留 RPM，TPM 仅调整实际预扣且尚未过期的分钟键。日、月硬配额以估算量准入，返回后按实际量结算，单次结算有可能超出余额。计量系统故障时不能保证所有计数都回填。视觉调用已收到响应时仍尝试记录密钥计次和脱敏审计，不会为修复计量再次请求供应商。核账时以供应商记录为准。

## 隔离验证

`tests/services/test_business_vision.py` 使用合成图和真实 OpenAI SDK 的 `httpx.MockTransport` 验证两种协议、图片缺失、限流、取消、计量及日志脱敏。`tests/integration/test_business_vision_postgresql.py` 仅接受 `BUSINESS_VISION_POSTGRES_DSN` 指定的本机隔离库，验证真实套餐、模型和多密钥筛选、事务隔离及事务提交后的审计投递。测试拦截外部模型请求、Redis 和消息投递，不需要真实密钥或客户图片。
