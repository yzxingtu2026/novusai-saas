# 域名 HTTPS 与自动续期

默认域名与入口已托管的自定义域名使用部署侧的公网 TLS 观测结果。域名卡片和详情显示证书签发机构、有效期、核验时间及续期状态。没有近期观测证据时显示「线上状态未确认」。证书文件信息与线上状态分开显示。

## 部署侧采集

在反向代理宿主机上定期运行 `deploy/publish_edge_https_status.py`。采集器使用系统 CA 验证指定主机的 TLS 证书并按配置检查本机入口和续期任务。示例配置位于应用容器之外，由部署运维维护。

```json
{
  "scopes": {
    "*.example.com": {
      "probe_host": "tenant.example.com",
      "verify_loopback": true
    }
  }
}
```

`scopes` 可包含精确主机名。通配范围的 `probe_host` 必须是该范围的一层子域。为已上线的续期任务配置 `renewal.cron_file` 与 `renewal.command_sha256`，由采集器核对活动 cron 服务下的任务。若需附带完整公开证书链，可将 `public_certificate_file` 指向反向代理使用的公开 PEM。采集器核对该文件首张证书与公网叶证书的 SHA-256 指纹。

```sh
python3 -I -B deploy/publish_edge_https_status.py \
  --config /etc/novusai/edge-https.json \
  --output /var/lib/novusai/edge-https-public/https-status.json
```

推荐每五分钟运行一次。采集器原子替换输出文件，部署时把专用输出目录以只读方式挂载到应用。用 `DOMAIN_EDGE_HTTPS_STATUS_PATH` 指向容器内 JSON，用 `DOMAIN_EDGE_HTTPS_MANAGED_DOMAINS` 登记由反向代理托管的精确自定义域名，以逗号分隔。API 和负责应用证书签发或发布的进程需要使用一致的入口托管配置。

应用读取版本 1 的公开状态快照。精确主机优先，通配证据仅适用于平台默认域名的一层子域。证据超过 20 分钟后显示未确认。快照可包含公开叶证书及可用的公开中间链。SSL 查看权限允许企业或平台管理员按域名范围读取和复制公开 PEM。

## 应用托管域名

普通自定义域名按页面返回的 TXT 记录完成归属验证，CNAME 作为接入建议。具备签发权限的管理员可申请平台证书并启用自动续期。启用需要可用的 DNS 提供方和续期调度。已存在的有效或过期平台证书可继续使用手动续期和自动续期开关。签发排队、证书入库和公网 HTTPS 生效分别核验。
