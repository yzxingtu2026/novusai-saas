# 域名 HTTPS 证据

部署入口可把公开证书元数据原子写入 JSON 文件，并通过 `DOMAIN_EDGE_HTTPS_STATUS_PATH` 提供给 API 容器。应用只读本地文件，不连接企业域名、不读取部署凭据。部署入口应先写临时文件，再以同目录重命名覆盖目标文件。

```json
{
  "version": 1,
  "checked_at": "2026-12-07T16:00:00Z",
  "domains": {
    "*.tenant.example.com": {
      "certificate": {
        "issuer": "Example CA",
        "issued_at": "2026-12-01T00:00:00Z",
        "expires_at": "2027-03-01T00:00:00Z",
        "fingerprint_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
      },
      "renewal": "scheduled"
    }
  }
}
```

`domains` 可用精确域名；通配键仅匹配 `TENANT_DOMAIN_SUFFIX` 下的一层默认域名。精确键优先。`certificate` 可为 `null`，`renewal` 为 `scheduled` 或 `unknown`。证据超过 20 分钟、缺失或无效时 API 报告 `unknown`，不推断 HTTPS 已上线。未设置新路径时，默认域继续使用 `MANAGED_HTTPS_CERTIFICATE_PATH` 读取公开 PEM 的旧方式。

已验证域名响应中的 `edge_https` 是部署层证书及运维续签状态；应用签发证书的 `ssl_status` 和 `ssl/auto-renew` 是独立状态。默认域与部署入口精确管理的域名不返回建议 CNAME，也不进入单域 ACME 签发。普通自定义域名保留建议 CNAME 与归属验证 TXT。已验证的普通自定义域名可对 `POST .../ssl/provision` 提交 `{"require_auto_renew":true}`；启用前检查 DNS 提供方及 SSL 续期巡检任务。API 返回签发排队状态不代表证书已发布到反向代理，发布后应以部署入口元数据确认线上证书。
