/** Same-origin login-provider API. Browser cookies never leave the callback origin. */
import { TokenStorage } from '#/store/shared/token-storage';

export type LoginSide = 'admin' | 'tenant';

export interface ProviderConfig {
  corp_id: string;
  agent_id: string;
  callback_host: string;
  enabled: boolean;
  secret_set: boolean;
}

export interface ProviderConfigInfo {
  config: null | ProviderConfig;
  domains: string[];
  callback_path: string;
}

async function call<T>(
  path: string,
  method: 'DELETE' | 'GET' | 'POST' | 'PUT' = 'GET',
  body?: unknown,
  side?: LoginSide,
): Promise<T> {
  const token = side ? TokenStorage.getToken(side) : null;
  const response = await fetch(path, {
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: 'same-origin',
    headers: {
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    method,
    redirect: 'error',
  });
  const envelope = (await response.json()) as {
    code: number;
    data: T;
    message: string;
  };
  if (!response.ok || envelope.code !== 0) {
    throw new Error(envelope.message || '登录提供方请求失败');
  }
  return envelope.data;
}

export const loginProviderApi = {
  availability: (side: LoginSide) =>
    call<{ available: boolean }>(`/api/public/login-provider/${side}`),
  startLogin: (side: LoginSide) =>
    call<{ authorize_url: string }>(
      `/api/public/login-provider/${side}/start`,
      'POST',
      {
        router_mode:
          import.meta.env.VITE_ROUTER_HISTORY === 'hash' ? 'hash' : 'history',
      },
    ),
  exchangeLogin: (side: LoginSide, ticket: string) =>
    call<{ access_token: string; refresh_token: string }>(
      `/api/public/login-provider/${side}/exchange`,
      'POST',
      { ticket },
    ),
  config: (side: LoginSide) =>
    call<ProviderConfigInfo>(
      `/${side}/login-provider/config`,
      'GET',
      undefined,
      side,
    ),
  saveConfig: (
    side: LoginSide,
    value: Omit<ProviderConfig, 'secret_set'> & { secret?: string },
  ) =>
    call<ProviderConfig>(`/${side}/login-provider/config`, 'PUT', value, side),
  test: (side: LoginSide) =>
    call<{ callback_verified: boolean; credentials_valid: boolean }>(
      `/${side}/login-provider/test`,
      'POST',
      undefined,
      side,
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
      {
        password,
        router_mode:
          import.meta.env.VITE_ROUTER_HISTORY === 'hash' ? 'hash' : 'history',
      },
      side,
    ),
  exchangeBinding: (side: LoginSide, ticket: string) =>
    call<{ bound: boolean }>(
      `/${side}/login-provider/binding/exchange`,
      'POST',
      { ticket },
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
