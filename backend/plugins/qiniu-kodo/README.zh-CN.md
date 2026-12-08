# 七牛云 Kodo 存储插件

[七牛云对象存储（Kodo）](https://www.qiniu.com/products/kodo)驱动插件，支持 imageView2 原生图片处理。

## 功能

- **对象存储** — 通过七牛云 Kodo 上传、下载、删除和列举文件
- **图片处理** — imageView2 原生图片处理（缩放、裁剪、水印、格式转换）
- **签名 URL** — 限时签名 URL，安全访问文件
- **自定义域名** — 支持绑定 CDN 自定义域名

## 配置

在**平台设置 → 存储配置**中填写存储凭证。已获自配置权限的企业也可以在自己的存储配置页填写。

| 字段 | 说明 |
|------|------|
| `access_key` | 七牛 AccessKey |
| `secret_key` | 七牛 SecretKey |
| `root_path` | Kodo 存储桶名称，兼容已有的 `options.bucket` |
| `base_url` | 七牛云空间已绑定的 HTTPS 下载域名，私有空间可留空 |
| `is_private` | 存储桶是否私有 |

私有空间开关应与七牛云空间的访问权限一致。私有空间的「访问域名」可留空，系统会通过七牛原生 HTTPS 源站生成签名下载链接。填写时请使用该空间已绑定的 HTTPS 下载域名，公有空间必须填写。七牛的 S3 API 地址用于 S3 兼容驱动的 Endpoint URL。重新进入配置页可看到已配置的凭据提示，凭据留空会继续使用当前配置对应的已保存密钥。

## 架构

- **插件名**: `qiniu-kodo`
- **驱动代码**: `qiniu-kodo`
- **驱动类**: `KodoStorageDriver`
- **能力声明**: `storage:read`、`storage:write`
- **定价**: 免费

## 依赖

- `qiniu` >= 7.18.0
