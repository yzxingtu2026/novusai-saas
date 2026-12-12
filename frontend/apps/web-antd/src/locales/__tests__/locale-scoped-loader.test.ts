import { createApp } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

function getNestedMessage(messages: unknown, path: string): unknown {
  let current = messages;
  for (const segment of path.split('.')) {
    if (!current || typeof current !== 'object') {
      return current;
    }
    current = (current as Record<string, unknown>)[segment];
  }
  return current;
}

describe('scoped locale loader', () => {
  beforeEach(() => {
    vi.resetModules();
  });

  it('keeps shared and root user text in base while loading endpoint text on demand', async () => {
    const { ensureLocaleScope, i18n } = await import('../index');
    const getLocaleMessage = (path: string) =>
      getNestedMessage(i18n.global.getLocaleMessage('zh-CN'), path);

    await ensureLocaleScope('zh-CN', 'base');

    expect(getLocaleMessage('shared.auth.login')).toBe('登录');
    expect(getLocaleMessage('user.home.title')).toBe('AI 服务门户');
    expect(getLocaleMessage('public.platformHome.title')).toBeUndefined();
    expect(getLocaleMessage('admin.auth.title')).toBeUndefined();
    expect(getLocaleMessage('tenant.dashboard.title')).toBeUndefined();

    await ensureLocaleScope('zh-CN', 'public');
    expect(getLocaleMessage('public.platformHome.title')).toBe('平台公开首页');
    expect(getLocaleMessage('admin.auth.title')).toBeUndefined();

    await ensureLocaleScope('zh-CN', 'admin-auth');
    expect(getLocaleMessage('admin.auth.title')).toBe('平台管理系统');
    expect(getLocaleMessage('admin.dashboard.title')).toBeUndefined();
    expect(getLocaleMessage('tenant.auth.title')).toBeUndefined();

    await ensureLocaleScope('zh-CN', 'admin');
    expect(getLocaleMessage('admin.dashboard.title')).toBe('控制台');
    expect(getLocaleMessage('tenant.auth.title')).toBeUndefined();
  });

  it('fills the current page dictionary after language changes and same-language endpoint navigation', async () => {
    const {
      ensureLocaleScope,
      i18n,
      loadLocaleMessages,
      setActiveLocaleScope,
      setupI18n,
    } = await import('../index');
    const getLocaleMessage = (locale: string, path: string) =>
      getNestedMessage(i18n.global.getLocaleMessage(locale), path);

    setActiveLocaleScope('admin-auth');
    await setupI18n(createApp({}), { defaultLocale: 'zh-CN' });
    expect(getLocaleMessage('zh-CN', 'admin.auth.title')).toBe('平台管理系统');
    expect(getLocaleMessage('zh-CN', 'admin.dashboard.title')).toBeUndefined();

    await loadLocaleMessages('en-US');
    expect(getLocaleMessage('en-US', 'admin.auth.title')).toBe(
      'Platform Administration',
    );
    expect(getLocaleMessage('en-US', 'admin.dashboard.title')).toBeUndefined();

    setActiveLocaleScope('admin');
    await ensureLocaleScope('en-US', 'admin');
    expect(getLocaleMessage('en-US', 'admin.dashboard.title')).toBe(
      'Dashboard',
    );

    setActiveLocaleScope('tenant-auth');
    await ensureLocaleScope('en-US', 'tenant-auth');
    expect(getLocaleMessage('en-US', 'tenant.auth.title')).toBe(
      'Tenant Management',
    );

    await loadLocaleMessages('zh-CN');
    expect(getLocaleMessage('zh-CN', 'tenant.auth.title')).toBe('企业管理系统');
    expect(getLocaleMessage('zh-CN', 'admin.dashboard.title')).toBeUndefined();

    setActiveLocaleScope('admin');
    await ensureLocaleScope('zh-CN', 'admin');
    expect(getLocaleMessage('zh-CN', 'admin.dashboard.title')).toBe('控制台');
  });
});
