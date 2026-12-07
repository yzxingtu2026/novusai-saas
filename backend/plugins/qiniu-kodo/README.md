# Qiniu Kodo Storage Plugin

Object storage driver for [Qiniu Kodo](https://www.qiniu.com/products/kodo), with native imageView2 image processing support.

## Features

- **Object Storage** — Upload, download, delete, and list files via Qiniu Kodo
- **Image Processing** — Native imageView2 image processing (resize, crop, watermark, format conversion)
- **Signed URLs** — Time-limited presigned URLs for secure file access
- **Custom Domain** — Support for custom CDN domain binding

## Configuration

Storage credentials are configured in **Platform Settings → Storage**, not in the plugin config. Required fields:

| Field | Description |
|-------|-------------|
| `access_key` | Qiniu AccessKey |
| `secret_key` | Qiniu SecretKey |
| `bucket` | Kodo Bucket name |
| `base_url` | Download domain bound to the bucket, for example `https://cdn.example.com` |

For the native Qiniu driver, enter the bucket's bound download domain in Base URL. The Qiniu S3 API address belongs in the S3-compatible driver's Endpoint URL field. Match the Private Bucket switch to the bucket's access policy. Saved credentials are indicated in the form and can be left blank to keep them for the same storage configuration.

## Architecture

- **Plugin name**: `qiniu-kodo`
- **Driver code**: `qiniu-kodo`
- **Driver class**: `KodoStorageDriver`
- **Capabilities**: `storage:read`, `storage:write`
- **Pricing**: Free

## Dependencies

- `qiniu` >= 7.14
