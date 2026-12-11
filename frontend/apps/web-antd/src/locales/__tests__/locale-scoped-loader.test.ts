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
});
