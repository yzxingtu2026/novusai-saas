// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from 'vitest';

import { TokenStorage } from '#/store/shared/token-storage';

import { loginProviderApi } from '../login-provider';

vi.mock('#/locales/runtime-locale', () => ({
  resolveRuntimeLocale: () => 'zh-CN',
}));

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('starts a same-origin browser-bound login without adding secrets to the URL', async () => {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({
      code: 0,
      data: {
        authorize_url: 'https://login.work.weixin.qq.com/wwlogin/sso/login',
      },
      message: 'ok',
    }),
  });
  vi.stubGlobal('fetch', fetchMock);

  await loginProviderApi.startLogin('tenant');
  expect(fetchMock).toHaveBeenCalledWith(
    '/api/public/login-provider/tenant/start',
    expect.objectContaining({
      credentials: 'same-origin',
      method: 'POST',
      redirect: 'error',
    }),
  );
});

it('exchanges a browser-held binding receipt with the current admin token and an empty body', async () => {
  vi.spyOn(TokenStorage, 'getToken').mockReturnValue('existing-session');
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ code: 0, data: { bound: true }, message: 'ok' }),
  });
  vi.stubGlobal('fetch', fetchMock);

  await loginProviderApi.exchangeBinding('admin');
  const [path, options] = fetchMock.mock.calls[0] as [string, RequestInit];
  expect(path).toBe('/admin/login-provider/binding/exchange');
  expect(options.body).toBeUndefined();
  expect(options.headers).toMatchObject({
    Authorization: 'Bearer existing-session',
  });
});

it('does not forward server response text to login or profile errors', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      ok: false,
      json: async () => ({
        code: 5000,
        message: 'synthetic-private-error',
      }),
    }),
  );
  await expect(loginProviderApi.exchangeLogin('tenant')).rejects.toThrow(
    'Login provider request failed',
  );
});

it('preserves the status of a session failure without reading the response body', async () => {
  const json = vi.fn();
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({ ok: false, status: 401, json }),
  );

  await expect(loginProviderApi.binding('tenant')).rejects.toMatchObject({
    status: 401,
    message: 'Login provider request failed',
  });
  expect(json).not.toHaveBeenCalled();
});
