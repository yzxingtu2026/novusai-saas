import type { LoginSide } from '#/api/shared/login-provider';

import {
  HOME_PATHS,
  normalizeEndpointNavigationPath,
} from '#/constants/endpoints';

export interface LoginProviderReturn {
  flow: 'bind' | 'login';
  result: 'error' | 'ok';
  side: LoginSide;
}

const RETURN_KEYS = ['wecom_flow', 'wecom_scope', 'wecom_result'] as const;
const LOGIN_TARGET_TTL = 5 * 60 * 1000;

function loginTargetKey(side: LoginSide) {
  return `wecom-login-target:${side}`;
}

export function saveWeComLoginTarget(
  side: LoginSide,
  candidate: unknown,
  now = Date.now(),
) {
  try {
    sessionStorage.removeItem(loginTargetKey(side));
  } catch {
    return;
  }
  if (typeof candidate !== 'string') return;
  const raw = candidate.trim();
  if (!raw.startsWith('/') || raw.startsWith('//') || raw.includes('\\')) return;
  const path = normalizeEndpointNavigationPath(raw, side);
  if (path === HOME_PATHS[side] && raw !== HOME_PATHS[side]) return;
  try {
    sessionStorage.setItem(
      loginTargetKey(side),
      JSON.stringify({ path, expiresAt: now + LOGIN_TARGET_TTL }),
    );
  } catch {
    // Storage may be disabled; the existing default login destination remains valid.
  }
}

export function consumeWeComLoginTarget(
  side: LoginSide,
  now = Date.now(),
): string | undefined {
  try {
    const key = loginTargetKey(side);
    const raw = sessionStorage.getItem(key);
    sessionStorage.removeItem(key);
    if (!raw) return;
    const value = JSON.parse(raw) as { expiresAt?: unknown; path?: unknown };
    if (
      typeof value.expiresAt !== 'number' ||
      value.expiresAt <= now ||
      typeof value.path !== 'string'
    ) {
      return;
    }
    return normalizeEndpointNavigationPath(value.path, side);
  } catch {
    return;
  }
}

export function readLoginProviderReturn(href: string): {
  cleanUrl?: string;
  returned: LoginProviderReturn | null;
} {
  const url = new URL(href);
  const [flow, side, result] = RETURN_KEYS.map((key) =>
    url.searchParams.getAll(key),
  );
  if (RETURN_KEYS.every((key) => !url.searchParams.has(key))) {
    return { returned: null };
  }
  for (const key of RETURN_KEYS) url.searchParams.delete(key);
  const cleanUrl = url.href;
  if (
    url.pathname === '/' &&
    flow?.length === 1 &&
    (flow[0] === 'bind' || flow[0] === 'login') &&
    side?.length === 1 &&
    (side[0] === 'admin' || side[0] === 'tenant') &&
    result?.length === 1 &&
    (result[0] === 'error' || result[0] === 'ok')
  ) {
    return {
      cleanUrl,
      returned: { flow: flow[0], result: result[0], side: side[0] },
    };
  }
  return { cleanUrl, returned: null };
}

export function resolveWeComAuthorization(href: string) {
  let url: URL;
  try {
    url = new URL(href);
  } catch {
    return;
  }
  if (
    url.origin !== 'https://login.work.weixin.qq.com' ||
    url.pathname !== '/wwlogin/sso/login' ||
    url.username ||
    url.password
  ) {
    return;
  }
  return url.href;
}
