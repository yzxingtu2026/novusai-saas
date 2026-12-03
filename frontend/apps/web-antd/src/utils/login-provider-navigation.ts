import type { LoginSide } from '#/api/shared/login-provider';

export interface LoginProviderReturn {
  flow: 'bind' | 'login';
  result: 'error' | 'ok';
  side: LoginSide;
}

const RETURN_KEYS = ['wecom_flow', 'wecom_scope', 'wecom_result'] as const;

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
