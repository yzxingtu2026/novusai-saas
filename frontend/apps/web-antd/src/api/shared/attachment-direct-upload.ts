export interface DirectUploadTicket {
  expires_in: number;
  fields: Record<string, string>;
  upload_id: string;
  upload_url: string;
}

interface DirectUploadOptions {
  onProgress?: (percent: number) => void;
  signal?: AbortSignal;
}

/** Only transfer provider form fields. Never use the application HTTP client here. */
export async function uploadDirectObject(
  ticket: DirectUploadTicket,
  file: Blob,
  { onProgress, signal }: DirectUploadOptions = {},
): Promise<void> {
  signal?.throwIfAborted();
  if (
    !/^https:\/\/(?:up|upload)(?:-[a-z0-9-]+)?\.(?:qiniup\.com|qbox\.me|qiniu\.com)\/?$/.test(
      ticket.upload_url,
    ) ||
    !ticket.fields?.key ||
    !ticket.fields.token
  ) {
    throw new Error('Invalid object storage destination');
  }
  const data = new FormData();
  data.append('token', ticket.fields.token);
  data.append('key', ticket.fields.key);
  data.append('file', file, 'object');
  await new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    const fail = () => reject(new Error('Object storage upload failed'));
    xhr.open('POST', ticket.upload_url);
    xhr.withCredentials = false;
    xhr.timeout = Math.min(900, ticket.expires_in) * 1000;
    xhr.addEventListener('error', fail);
    xhr.addEventListener('timeout', fail);
    xhr.addEventListener('abort', () =>
      reject(new DOMException('Upload cancelled', 'AbortError')),
    );
    xhr.addEventListener('load', () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else fail();
    });
    xhr.addEventListener('loadend', () =>
      signal?.removeEventListener('abort', abort),
    );
    if (onProgress) {
      xhr.upload.addEventListener('progress', (event) => {
        if (event.lengthComputable && event.total > 0) {
          onProgress(Math.round((event.loaded / event.total) * 100));
        }
      });
    }
    signal?.addEventListener('abort', abort, { once: true });
    try {
      xhr.send(data);
    } catch (error) {
      signal?.removeEventListener('abort', abort);
      reject(error);
    }
  });
}

/** Native Kodo ETag uses SHA-1 per 4 MiB block, never an application SHA-256. */
export async function kodoETag(file: Blob, signal?: AbortSignal) {
  const blockSize = 4 * 1024 * 1024;
  const count = Math.max(1, Math.ceil(file.size / blockSize));
  const blocks = new Uint8Array(count * 20);
  for (let i = 0; i < count; i++) {
    signal?.throwIfAborted();
    const bytes = await file
      .slice(i * blockSize, (i + 1) * blockSize)
      .arrayBuffer();
    const block = await crypto.subtle.digest('SHA-1', bytes);
    blocks.set(new Uint8Array(block), i * 20);
  }
  signal?.throwIfAborted();
  const digest =
    count > 1
      ? new Uint8Array(await crypto.subtle.digest('SHA-1', blocks))
      : blocks;
  return btoa(String.fromCodePoint(count > 1 ? 150 : 22, ...digest))
    .replaceAll('+', '-')
    .replaceAll('/', '_');
}

export async function describeDirectFile(
  file: Blob & { name?: string },
  signal?: AbortSignal,
) {
  let mime = /^[a-z0-9.+_-]+\/[a-z0-9.+_-]+$/.test(file.type)
    ? file.type
    : 'application/octet-stream';
  // Windows may have no PSD association. Kodo identifies the Photoshop
  // signature even when the multipart form uses application/octet-stream.
  if (/\.psd$/i.test(file.name ?? '')) {
    signal?.throwIfAborted();
    const header = new Uint8Array(await file.slice(0, 6).arrayBuffer());
    if (
      header.length === 6 &&
      [56, 66, 80, 83, 0, 1].every((byte, index) => header[index] === byte)
    ) {
      mime = 'image/vnd.adobe.photoshop';
    }
  }
  return {
    etag: await kodoETag(file, signal),
    filename: file.name || 'file',
    mime_type: mime,
    size: file.size,
  };
}
