import type { DirectUploadTicket } from './attachment-direct-upload';

import type { ApiRequestOptions } from '#/utils/request';

import { requestClient } from '#/utils/request';

import {
  describeDirectFile,
  uploadDirectObject,
} from './attachment-direct-upload';

export async function uploadOrdinaryDirect<
  T extends { attachment: { id: number } },
>(
  prefix: string,
  params: {
    business_id?: number;
    business_type?: string;
    file: Blob | File;
    tenant_id?: number;
    visibility?: 'private' | 'public';
  },
  onProgress?: (progress: { percent: number }) => void,
  options?: ApiRequestOptions,
): Promise<T> {
  const { file, business_type, business_id, tenant_id, visibility } = params;
  const signal = options?.signal;
  const path = `${prefix}/direct-upload/`;
  const descriptor = await describeDirectFile(file, signal);
  const ticket = await requestClient.post<DirectUploadTicket | T>(
    `${path}init`,
    {
      ...descriptor,
      business_id,
      business_type,
      visibility,
      tenant_id: prefix === '/admin/attachments' ? (tenant_id ?? 0) : undefined,
    },
    options,
  );
  if ('attachment' in ticket && ticket.attachment?.id) {
    onProgress?.({ percent: 100 });
    return ticket;
  }
  if (!('upload_id' in ticket) || !ticket.upload_id) {
    throw new Error('Invalid storage response');
  }
  const body = { upload_id: ticket.upload_id };
  try {
    await uploadDirectObject(
      ticket,
      file.slice(0, file.size, descriptor.mime_type),
      {
        onProgress: (percent) =>
          onProgress?.({ percent: Math.round(5 + percent * 0.9) }),
        signal,
      },
    );
    signal?.throwIfAborted();
    const complete = () =>
      requestClient.post<T>(`${path}complete`, body, {
        timeout: 120_000,
        ...options,
      });
    let result: T;
    try {
      result = await complete();
    } catch (error) {
      signal?.throwIfAborted();
      // Only repeat confirmation when the outcome is unknown. Never re-upload.
      if (
        !['ECONNABORTED', 'ERR_NETWORK', 'ETIMEDOUT'].includes(
          (error as { code?: string })?.code ?? '',
        )
      )
        throw error;
      result = await complete();
    }
    onProgress?.({ percent: 100 });
    return result;
  } catch (error) {
    // A late cancellation cannot erase a committed attachment.
    void requestClient
      .post(`${path}abort`, body, { timeout: 10_000 })
      .catch(() => {});
    throw error;
  }
}
