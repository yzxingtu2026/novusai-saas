# Qiniu Kodo Storage Plugin

Object storage driver for [Qiniu Kodo](https://www.qiniu.com/products/kodo), with native imageView2 image processing support.

## Features

- **Object Storage** — Upload, download, delete, and list files via Qiniu Kodo
- **Image Processing** — Native imageView2 image processing (resize, crop, watermark, format conversion)
- **Signed URLs** — Time-limited presigned URLs for secure file access
- **Custom Domain** — Support for custom CDN domain binding
- **Browser uploads** — Attachment APIs issue a short lived, single object form. The browser sends multipart data only to an HTTPS Qiniu upload node; completion verifies the object size, MIME type and native QETag. Non-Qiniu drivers explicitly opt out and retain the existing upload path.

## Configuration

Configure storage credentials in **Platform Settings → Storage**. Tenants with self-configuration enabled can also enter credentials on their own storage configuration page.

| Field | Description |
|-------|-------------|
| `access_key` | Qiniu AccessKey |
| `secret_key` | Qiniu SecretKey |
| `root_path` | Kodo bucket name (`options.bucket` is an existing alias) |
| `base_url` | HTTPS download domain bound to the bucket. Optional for a private bucket. |
| `is_private` | Whether the bucket is private |

Upload hosts are discovered by the SDK for the configured bucket. Tickets are bound to the current actor, tenant, purpose, and storage configuration and cannot be reused after expiry.

If your site sets a Content Security Policy, include the actual HTTPS upload nodes for the bucket region and the file delivery origin in `connect-src`. Check CORS for each browser origin. After changing regions or domains, upload, read and remove a synthetic image from that origin.

Match the Private Bucket switch to the bucket's access policy. Leave Base URL blank for a private bucket to use signed downloads from Qiniu's native HTTPS origin. If you specify a Base URL, enter the HTTPS download domain bound to the bucket. Public buckets require this download domain. The Qiniu S3 API address belongs in the S3-compatible driver's Endpoint URL field. Saved credentials are indicated in the form and can be left blank to keep them for the same storage configuration.

The connection test writes a unique synthetic object and checks that the configured download domain, or the native origin for a private bucket, returns those exact bytes over HTTPS. The download uses the validated address, retains the domain for TLS verification, limits response size and duration, and rejects redirects. After a confirmed write, the test removes the object and checks that it is absent.

Public attachments require a public bucket. Private attachments require a private bucket. A mismatch returns HTTP `422` with reason `qiniu_visibility_conflict` before the upload writes an object.

ERP and Design integrations follow the same convention: leave the domain blank when a private bucket has no bound domain, obtain short-lived signed original or thumbnail URLs through the attachment API, and do not treat Qiniu's system CNAME as a download domain or persist signed URLs for long-term reuse.

## Architecture

- **Plugin name**: `qiniu-kodo`
- **Driver code**: `qiniu-kodo`
- **Driver class**: `KodoStorageDriver`
- **Capabilities**: `storage:read`, `storage:write`
- **Pricing**: Free

## Dependencies

- `qiniu` >= 7.18.0
