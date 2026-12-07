// @vitest-environment happy-dom
import type { InternalAxiosRequestConfig } from 'axios';

import { describe, expect, it, vi } from 'vitest';

import { createRequestInterceptor } from '../interceptors';
import { RequestClient } from '../request-client';

describe('request client headers', () => {
  it('does not attach browser cache-control headers by default', () => {
    const client = new RequestClient({ baseURL: 'http://test' });
    const defaults = JSON.stringify(client.instance.defaults.headers);

    expect(defaults).not.toContain('Cache-Control');
    expect(defaults).not.toContain('cache-control');
    expect(defaults).not.toContain('Pragma');
    expect(defaults).not.toContain('pragma');
  });
});

describe('file upload', () => {
  it.each([undefined, true])(
    'keeps the caller signal, explicit timeout and progress handler with duplicate option %s',
    async (cancelDuplicateRequest) => {
      const controller = new AbortController();
      const { signal } = controller;
      const onUploadProgress = vi.fn();
      const client = new RequestClient({
        baseURL: 'http://test',
        timeout: 15_000,
      });
      client.addRequestInterceptor(
        createRequestInterceptor(
          client,
          { getRefreshToken: () => null, getToken: () => null },
          () => 'zh-CN',
          { showLoading: vi.fn(), showMessage: vi.fn(), t: (key) => key },
        ),
      );
      const adapter = vi.fn(async (config: InternalAxiosRequestConfig) => {
        config.onUploadProgress?.({
          bytes: 4,
          lengthComputable: true,
          loaded: 4,
          total: 8,
        });
        return {
          config,
          data: { uploaded: true },
          headers: {},
          status: 200,
          statusText: 'OK',
        };
      });

      await client.upload(
        '/tenant/attachments/upload',
        { file: new Blob(['test']) },
        {
          adapter,
          cancelDuplicateRequest,
          onUploadProgress,
          signal,
          timeout: 120_000,
        },
      );

      const request = adapter.mock.calls[0]?.[0];
      expect(request?.signal?.aborted).toBe(false);
      controller.abort();
      expect(request?.signal?.aborted).toBe(true);
      if (!cancelDuplicateRequest) {
        expect(request?.signal).toBe(signal);
      }
      expect(request?.timeout).toBe(120_000);
      expect(onUploadProgress).toHaveBeenCalledExactlyOnceWith({
        bytes: 4,
        lengthComputable: true,
        loaded: 4,
        total: 8,
      });
    },
  );
});
