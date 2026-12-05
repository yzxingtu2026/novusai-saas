# NovusAI SaaS Backend

依赖以 **`pyproject.toml`** 声明、**`uv.lock`** 锁定版本（须提交到仓库）。

## 安装

```bash
uv sync --extra dev
```

未安装 [uv](https://docs.astral.sh/uv/) 时：

```bash
pip install -e ".[dev]"
```

更多环境变量、迁移与启动命令见仓库根目录 **`README.md`**。

## 仓储租户归属

`TenantRepository.create(data)` 和 `create_many(data_list)` 按仓储的
租户写入归属并保留调用方字典。模型声明 `owner_tenant_id` 时使用该字段。
映射到同一列的 `tenant_id` 别名随之使用同一归属。

`get_next_sort_order(**scope_filters)` 和
`batch_update_sort_order(ordered_ids, **scope_filters)` 都在 SQL 中应用
租户归属、数据权限和模型声明的排序范围。`tenant_id=None` 对应平台
记录。`parent_id=None` 对应根层级。事务由调用方提交或回滚。

| 场景 | 预期 |
| --- | --- |
| 在租户仓储批量创建 | 每条新记录归当前仓储的租户 |
| 为根层级重新排序 | 只更新处于数据权限内的本租户根层级记录 |
| 使用 `tenant_id=None` 的租户仓储 | 归属或查询范围为 SQL NULL |

`tests/integration/test_tenant_repository_bulk_admission_postgresql.py` 和
`tests/integration/test_tenant_repository_sorting_scope_postgresql.py` 使用独立
PostgreSQL 校验实际写入、排序和回滚。测试分别由
`TENANT_BULK_POSTGRES_DSN` 和 `TENANT_SORTING_POSTGRES_DSN` 指定测试连接。

## 租户会话

租户访问令牌和刷新令牌都必须包含与数据库当前值匹配的
`tenant_session_epoch`。缺少该字段的旧会话在升级后需重新登录。
人工智能代理签发短时令牌时遵循[内部 API 的会话校验规则](../docs/ai-runtime/internal-api.md)。

平台、企业和用户端刷新令牌均只能成功交换一次。并发刷新中只有首个请求可完成，
已完成的刷新令牌再次出现时会撤销同一刷新族。已有租户令牌若带当前代际但未带
刷新族声明，可按旧刷新令牌的标识继续轮换。注销会撤销当前会话的刷新族。
撤销标记覆盖访问令牌、刷新令牌和后台可配置会话的有效期。
登录和刷新依赖 Redis 登记会话，无法验证撤销状态时拒绝令牌。

## 登录限流和调试

三个登录端使用 Redis 共享计数，沿用每个客户端 60 秒内 10 次的限制。
由反向代理转发时，在 `TRUSTED_PROXY_IPS` 中配置直接代理的 IP 或网络
CIDR，多个值用逗号分隔。空配置使用连接对端的地址。

`APP_ENV=production` 时使用 `DEBUG=false`。生产环境关闭调试响应及
Swagger、ReDoc 和 OpenAPI 文档入口。

## 持久化通知投递

通知意图随业务事务提交。后台投递前按当前生效的模板校验渠道，空渠道配置沿用
站内信和 WebSocket 默认值。排队后移除某个渠道时，即使原请求使用强制发送，
该渠道也会记录为已跳过。SMTP 建立连接后、提交邮件前会再次校验渠道。

同时投递站内信和 WebSocket 时，实时消息携带同一收件人的站内信编号，可直接标记已读或删除。投递前发现关联的站内信已删除时跳过推送。仅通过 WebSocket 发送的通知仍可在没有站内信编号时送达。

扩展渠道使用自己的渠道标识和
`NotificationDeliveryClaimRepository(sessions, channels={channel})`。扫描、
领取和租约状态变更均按该仓储的渠道范围执行。扩展工作进程在调用
`mark_submitting` 前校验最新接收人、来源和租户范围，提交租约围栏后才外发。
需要把最终授权核对和围栏放在同一事务的调用方，先按授权链路取得行锁，
再调用 `mark_submitting_in_transaction(db, claim, email=...)`。调用方负责提交或回滚；
只有事务成功提交后才能发起 HTTP、SMTP 等外发。该入口继续核对渠道、唯一租约、
到期时间，并保留原生邮件收件人和 WebSocket 站内信检查。
限流发生在外发前时，可调用 `defer(claim, delay_seconds=...)` 释放有效租约并
按数据库时钟和正数秒数重新排期，同时退还本次领取占用的尝试次数。过期的外发提交仍按
`uncertain` 处理。

提交提示可指定固定、已注册且接受 `delivery_id` 的 `task_name`，由调用方代码
选择任务。提示使用该任务的队列，消息仅携带投递编号。扩展工作进程用同一渠道
范围定期恢复到期投递。通知保留期任务清理的是站内信表，持久投递记录保存在独立表。

## AI 供应商与工具执行

在供应商记录中设置自定义 OpenAI 兼容地址。地址为空时使用官方 OpenAI
端点。请求使用校验后的连接地址并保留原主机名用于 TLS，关闭环境代理、
自动重定向与 SDK 自动重试。需要内网网关时，在对应供应商配置中显式启用
`allow_private_network`。音频附件下载仍使用独立的公网准入和大小限制。

工具执行仅允许系统管理的 Toolkit。生产及预发布环境使用受信子进程模式。
普通代码工具请求在隔离运行环境接入前返回执行受限错误。
