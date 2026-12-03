import { resolveRuntimeLocale } from '#/locales/runtime-locale';
import { TokenStorage } from '#/store/shared/token-storage';

export type LoginSide = 'admin' | 'tenant';

export class LoginProviderRequestError extends Error {
  constructor(readonly status: number) {
    super('Login provider request failed');
  }
}

async function call<T>(
  path: string,
  method: 'DELETE' | 'GET' | 'POST' = 'GET',
  body?: unknown,
  side?: LoginSide,
): Promise<T> {
  const token = side ? TokenStorage.getToken(side) : null;
  const response = await fetch(path, {
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: 'same-origin',
    headers: {
      'Accept-Language': resolveRuntimeLocale(),
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    method,
    redirect: 'error',
  });
  if (!response.ok) throw new LoginProviderRequestError(response.status);
  const envelope = (await response.json()) as {
    code: number;
    data: T;
  };
  if (envelope.code !== 0) throw new LoginProviderRequestError(response.status);
  return envelope.data;
}

export const loginProviderApi = {
  availability: (side: LoginSide) =>
    call<{ available: boolean }>(`/api/public/login-provider/${side}`),
  startLogin: (side: LoginSide) =>
    call<{ authorize_url: string }>(
      `/api/public/login-provider/${side}/start`,
      'POST',
      {},
    ),
  exchangeLogin: (side: LoginSide) =>
    call<{ access_token: string; refresh_token: string }>(
      `/api/public/login-provider/${side}/exchange`,
      'POST',
    ),
  binding: (side: LoginSide) =>
    call<{ bound: boolean; corp_id: null | string; userid: null | string }>(
      `/${side}/login-provider/binding`,
      'GET',
      undefined,
      side,
    ),
  startBinding: (side: LoginSide, password: string) =>
    call<{ authorize_url: string }>(
      `/${side}/login-provider/binding/start`,
      'POST',
      { password },
      side,
    ),
  exchangeBinding: (side: LoginSide) =>
    call<{ bound: boolean }>(
      `/${side}/login-provider/binding/exchange`,
      'POST',
      undefined,
      side,
    ),
  unbind: (side: LoginSide, password: string) =>
    call<{ bound: boolean }>(
      `/${side}/login-provider/binding`,
      'DELETE',
      { password },
      side,
    ),
};
