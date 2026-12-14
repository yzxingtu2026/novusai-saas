import type { ApiRequestOptions } from '#/utils/request';

import { requestClient } from '#/utils/request';

export interface DirectUploadTicket {
  abort_url: string;
  complete_url: string;
  expires_in: number;
  fields: Record<string, string>;
  upload_id: string;
  upload_url: string;
}

export interface DirectUploadInitParams {
  business_id?: number;
  business_type?: string;
  filename: string;
  hash?: string;
  mime_type?: string;
  size: number;
  visibility?: 'private' | 'public';
}

export function isDirectUploadUnsupported(error: unknown): boolean {
  const response = (error as { response?: { data?: unknown; status?: number } })
    ?.response;
  if (response?.status !== 422) return false;
  const payload = response.data as
    | { data?: { reason?: string }; reason?: string }
    | undefined;
  return (
    (payload?.data?.reason ?? payload?.reason) === 'direct_upload_unsupported'
  );
}

export async function initDirectUploadApi(
  endpoint: string,
  params: DirectUploadInitParams,
  options?: ApiRequestOptions,
  query?: Record<string, unknown>,
): Promise<DirectUploadTicket> {
  return requestClient.post<DirectUploadTicket>(
    `${endpoint}/direct-upload/init`,
    params,
    { ...options, params: query, timeout: options?.timeout ?? 15_000 },
  );
}

/** Upload directly to the provider with a credential-free multipart XHR. */
export async function uploadDirectObject(
  ticket: DirectUploadTicket,
  file: File | Blob,
  options: {
    onProgress?: (progress: { percent: number }) => void;
    signal?: AbortSignal;
  } = {},
): Promise<unknown> {
  const target = new URL(ticket.upload_url);
  const allowed =
    target.protocol === 'https:' &&
    /(?:^|\.)qiniup\.com$|(?:^|\.)qiniu\.com$|(?:^|\.)qbox\.me$|(?:^|\.)clouddn\.com$/i.test(
      target.hostname,
    );
  if (!allowed) throw new Error("Untrusted direct upload endpoint");

  const upload = new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const form = new FormData();
    for (const [name, value] of Object.entries(ticket.fields))
      form.append(name, value);
    form.append('file', file);
    xhr.open('POST', ticket.upload_url, true);
    xhr.withCredentials = false;
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable)
        options.onProgress?.({
          percent: Math.round((event.loaded * 100) / event.total),
        });
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else reject(new Error(`Direct upload failed (${xhr.status})`));
    };
    xhr.onerror = () => reject(new Error('Direct upload failed'));
    xhr.onabort = () =>
      reject(new DOMException("Upload cancelled", "AbortError"));
    const abort = () => xhr.abort();
    if (options.signal?.aborted) return abort();
    options.signal?.addEventListener("abort", abort, { once: true });
    xhr.send(form);
  });

  try {
    await upload;
  } catch (error) {
    try {
      await requestClient.post(
        ticket.abort_url,
        { upload_id: ticket.upload_id },
        { showErrorMessage: false, showCodeMessage: false },
      );
    } catch {
      // The server ticket remains bounded by its expiry and is never reused.
    }
    throw error;
  }
  options.onProgress?.({ percent: 100 });
  return requestClient.post(
    ticket.complete_url,
    { upload_id: ticket.upload_id },
    {
      cancelDuplicateRequest: false,
      timeout: 120_000,
    },
  );
}
