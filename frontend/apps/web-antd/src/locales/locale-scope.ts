import type { LocaleScope } from './locale-file-scope';

export type LocaleEndpoint = 'admin' | 'tenant' | 'user';

const AUTH_SCOPES: Record<LocaleEndpoint, LocaleScope> = {
  admin: 'admin-auth',
  tenant: 'tenant-auth',
  user: 'user-auth',
};

export interface ResolveLocaleScopeOptions {
  endpoint: LocaleEndpoint;
  hasToken: boolean;
  isLoginRoute: boolean;
  isPublicRoute: boolean;
  path: string;
  routeName?: string;
}

export function resolveLocaleScope({
  endpoint,
  hasToken,
  isLoginRoute,
  isPublicRoute,
  path,
  routeName,
}: ResolveLocaleScopeOptions): LocaleScope {
  if (endpoint === 'user' && path === '/') {
    return 'user';
  }

  if (routeName === 'SmsVerification') {
    return 'public';
  }

  if (endpoint === 'tenant' && routeName === 'TenantImpersonate') {
    return 'tenant-impersonate';
  }

  if (endpoint === 'user' && (path === '/auth' || path.startsWith('/auth/'))) {
    return AUTH_SCOPES.user;
  }

  if (isLoginRoute) {
    return AUTH_SCOPES[endpoint];
  }

  if (hasToken) {
    return endpoint;
  }

  if (isPublicRoute) {
    return endpoint === 'admin' && path === '/' ? 'public' : 'base';
  }

  return AUTH_SCOPES[endpoint];
}
