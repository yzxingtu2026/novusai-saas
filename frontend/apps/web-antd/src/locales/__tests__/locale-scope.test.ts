import { describe, expect, it } from 'vitest';

import { selectLocaleModules } from '../locale-file-scope';
import { resolveLocaleScope } from '../locale-scope';

describe('route locale scope selection', () => {
  it('loads only the current endpoint auth bundle for an unauthenticated login', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'tenant',
        hasToken: false,
        isLoginRoute: true,
        isPublicRoute: true,
        path: '/tenant/login',
      }),
    ).toBe('tenant-auth');
  });

  it('loads the authenticated endpoint bundle when a token exists', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'admin',
        hasToken: true,
        isLoginRoute: false,
        isPublicRoute: false,
        path: '/admin/dashboard',
      }),
    ).toBe('admin');
  });

  it('keeps a signed-in visit to login on the auth bundle before redirecting', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'tenant',
        hasToken: true,
        isLoginRoute: true,
        isPublicRoute: true,
        path: '/tenant/login',
      }),
    ).toBe('tenant-auth');
  });

  it('loads public text for the platform homepage', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'admin',
        hasToken: false,
        isLoginRoute: false,
        isPublicRoute: true,
        path: '/',
      }),
    ).toBe('public');
  });

  it('loads public text for the SMS verification route', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'admin',
        hasToken: false,
        isLoginRoute: false,
        isPublicRoute: true,
        path: '/sms-verification/demo',
        routeName: 'SmsVerification',
      }),
    ).toBe('public');
  });

  it('loads a dedicated message bundle for the public tenant impersonation route', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'tenant',
        hasToken: false,
        isLoginRoute: false,
        isPublicRoute: true,
        path: '/tenant/impersonate',
        routeName: 'TenantImpersonate',
      }),
    ).toBe('tenant-impersonate');
  });

  it('keeps the tenant impersonation scope when a tenant token exists', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'tenant',
        hasToken: true,
        isLoginRoute: false,
        isPublicRoute: true,
        path: '/tenant/impersonate',
        routeName: 'TenantImpersonate',
      }),
    ).toBe('tenant-impersonate');
  });

  it('loads the user endpoint for a tenant domain root page', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'user',
        hasToken: false,
        isLoginRoute: false,
        isPublicRoute: true,
        path: '/',
      }),
    ).toBe('user');
  });

  it('loads auth text before redirecting an unauthenticated protected route', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'user',
        hasToken: false,
        isLoginRoute: false,
        isPublicRoute: false,
        path: '/agents',
      }),
    ).toBe('user-auth');
  });

  it.each([
    ['/auth/register', 'Register'],
    ['/auth/forget-password', 'ForgetPassword'],
    ['/auth/code-login', 'CodeLogin'],
    ['/auth/qrcode-login', 'QrCodeLogin'],
    ['/auth/legal/privacy', 'UserLegalPrivacy'],
    ['/auth/legal/terms', 'UserLegalTerms'],
  ])('loads user auth text for public route %s', (path, routeName) => {
    expect(
      resolveLocaleScope({
        endpoint: 'user',
        hasToken: false,
        isLoginRoute: false,
        isPublicRoute: true,
        path,
        routeName,
      }),
    ).toBe('user-auth');
  });

  it('keeps an unrelated unknown public route on the base bundle', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'user',
        hasToken: false,
        isLoginRoute: false,
        isPublicRoute: true,
        path: '/public/unknown',
        routeName: 'UnknownPublicRoute',
      }),
    ).toBe('base');
  });

  it('keeps an unknown tenant public route on the base bundle', () => {
    expect(
      resolveLocaleScope({
        endpoint: 'tenant',
        hasToken: false,
        isLoginRoute: false,
        isPublicRoute: true,
        path: '/tenant/unknown-public',
        routeName: 'UnknownTenantPublicRoute',
      }),
    ).toBe('base');
  });

  it('loads only tenant login and impersonation messages for tenant impersonation', async () => {
    const tenantModules = {
      './langs/zh-CN/tenant/auth.json': () =>
        import('../langs/zh-CN/tenant/auth.json'),
      './langs/zh-CN/tenant/impersonate.json': () =>
        import('../langs/zh-CN/tenant/impersonate.json'),
      './langs/en-US/tenant/auth.json': () =>
        import('../langs/en-US/tenant/auth.json'),
      './langs/en-US/tenant/impersonate.json': () =>
        import('../langs/en-US/tenant/impersonate.json'),
      './langs/zh-CN/tenant/dashboard.json': () =>
        import('../langs/zh-CN/tenant/dashboard.json'),
      './langs/zh-CN/tenant/system/attachment.json': () =>
        import('../langs/zh-CN/tenant/system/attachment.json'),
    };
    const impersonationModules = selectLocaleModules(
      tenantModules,
      'tenant-impersonate',
    );
    const tenantPageModules = selectLocaleModules(tenantModules, 'tenant');

    expect(Object.keys(impersonationModules)).toEqual([
      './langs/zh-CN/tenant/auth.json',
      './langs/zh-CN/tenant/impersonate.json',
      './langs/en-US/tenant/auth.json',
      './langs/en-US/tenant/impersonate.json',
    ]);
    expect(tenantPageModules['./langs/zh-CN/tenant/auth.json']).toBeDefined();
    expect(
      tenantPageModules['./langs/zh-CN/tenant/impersonate.json'],
    ).toBeUndefined();
    const tenantPageAuth = (await tenantPageModules[
      './langs/zh-CN/tenant/auth.json'
    ]?.()) as { default: { refreshFailed: string } };
    expect(tenantPageAuth.default.refreshFailed).toBe(
      '刷新令牌失败，请重新登录',
    );

    const loadedMessages = await Promise.all(
      Object.entries(impersonationModules).map(async ([path, loadMessages]) => {
        const loaded = (await loadMessages()) as { default: unknown };
        return [path, loaded.default] as const;
      }),
    );
    const messagesByPath = new Map(loadedMessages);
    const zhAuthMessages = messagesByPath.get(
      './langs/zh-CN/tenant/auth.json',
    ) as { refreshFailed: string; title: string };
    const zhImpersonationMessages = messagesByPath.get(
      './langs/zh-CN/tenant/impersonate.json',
    ) as { invalidLink: string; loginFailed: string };
    const enAuthMessages = messagesByPath.get(
      './langs/en-US/tenant/auth.json',
    ) as { refreshFailed: string; title: string };
    const enImpersonationMessages = messagesByPath.get(
      './langs/en-US/tenant/impersonate.json',
    ) as { invalidLink: string; loginFailed: string };

    expect(zhAuthMessages.title).toBe('企业管理系统');
    expect(zhAuthMessages.refreshFailed).toBe('刷新令牌失败，请重新登录');
    expect(zhImpersonationMessages.invalidLink).toBe('无效的登录链接');
    expect(zhImpersonationMessages.loginFailed).toBe('登录失败，请重试');
    expect(enAuthMessages.title).toBe('Tenant Management');
    expect(enAuthMessages.refreshFailed).toBe(
      'Failed to refresh token, please login again',
    );
    expect(enImpersonationMessages.invalidLink).toBe('Invalid login link');
    expect(enImpersonationMessages.loginFailed).toBe(
      'Login failed, please try again',
    );
  });
});
