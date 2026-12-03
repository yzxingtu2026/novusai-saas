// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from 'vitest';

import { TokenStorage } from '#/store/shared/token-storage';

import { loginProviderApi } from '../login-provider';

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

it('puts the one-time exchange ticket in a POST body and keeps the admin token in a header', async () => {
  vi.spyOn(TokenStorage, 'getToken').mockReturnValue('existing-session');
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ code: 0, data: { bound: true }, message: 'ok' }),
  });
  vi.stubGlobal('fetch', fetchMock);

  await loginProviderApi.exchangeBinding('admin', 'one-time-ticket');
  const [path, options] = fetchMock.mock.calls[0] as [string, RequestInit];
  expect(path).toBe('/admin/login-provider/binding/exchange');
  expect(JSON.parse(String(options.body))).toEqual({
    ticket: 'one-time-ticket',
  });
  expect(options.headers).toMatchObject({
    Authorization: 'Bearer existing-session',
  });
});
