import { createApp } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

const rootComponent = {};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

describe('application locale loading races', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.doUnmock('../langs/en-US/user/auth.json');
  });

  it('loads a new page scope on a same-language request', async () => {
    const { i18n, loadLocaleMessages, setActiveLocaleScope, setupI18n } =
      await import('../index');
    setActiveLocaleScope('user-auth');
    await setupI18n(createApp(rootComponent), { defaultLocale: 'zh-CN' });

    setActiveLocaleScope('tenant');
    await loadLocaleMessages('zh-CN');

    expect(i18n.global.t('tenant.dashboard.title')).toBe('企业运营驾驶舱');
    expect('admin' in i18n.global.getLocaleMessage('zh-CN')).toBe(false);
  });

  it('loads the latest route scope before activating a language', async () => {
    const authImport = deferred<{ default: Record<string, string> }>();
    const authStarted = deferred<undefined>();
    vi.doMock('../langs/en-US/user/auth.json', async () => {
      authStarted.resolve(undefined);
      return authImport.promise;
    });

    const {
      ensureLocaleScope,
      i18n,
      loadLocaleMessages,
      setActiveLocaleScope,
      setupI18n,
    } = await import('../index');
    setActiveLocaleScope('user-auth');
    await setupI18n(createApp(rootComponent), { defaultLocale: 'zh-CN' });

    const switching = loadLocaleMessages('en-US');
    await authStarted.promise;
    setActiveLocaleScope('tenant');
    await ensureLocaleScope('zh-CN', 'tenant');
    expect(i18n.global.locale.value).toBe('zh-CN');

    authImport.resolve({ default: { title: 'User Authentication' } });
    await switching;
    expect(i18n.global.locale.value).toBe('en-US');
    expect(i18n.global.t('tenant.dashboard.title')).toBe(
      'Tenant Operations Cockpit',
    );
    expect('admin' in i18n.global.getLocaleMessage('en-US')).toBe(false);
  });

  it('keeps the newest request and retains scopes loaded before switching back', async () => {
    const authImport = deferred<{ default: Record<string, string> }>();
    const authStarted = deferred<undefined>();
    vi.doMock('../langs/en-US/user/auth.json', async () => {
      authStarted.resolve(undefined);
      return authImport.promise;
    });
    const {
      antdLocale,
      ensureLocaleScope,
      i18n,
      loadLocaleMessages,
      setActiveLocaleScope,
      setupI18n,
    } = await import('../index');
    setActiveLocaleScope('user-auth');
    await setupI18n(createApp(rootComponent), { defaultLocale: 'zh-CN' });

    const older = loadLocaleMessages('en-US');
    await authStarted.promise;
    setActiveLocaleScope('tenant');
    await ensureLocaleScope('zh-CN', 'tenant');
    await loadLocaleMessages('zh-CN');
    authImport.resolve({ default: { title: 'User Authentication' } });
    await older;
    expect(i18n.global.locale.value).toBe('zh-CN');
    expect(antdLocale.value.locale).toBe('zh-cn');

    await loadLocaleMessages('en-US');
    expect(i18n.global.t('tenant.dashboard.title')).toBe(
      'Tenant Operations Cockpit',
    );
    await loadLocaleMessages('zh-CN');
    expect(i18n.global.t('tenant.dashboard.title')).toBe('企业运营驾驶舱');
  });

  it('syncs widget locales for the shared language toggle entry point', async () => {
    const { antdLocale, setActiveLocaleScope, setupI18n } =
      await import('../index');
    const { loadLocaleMessages } = await import('@vben/locales');
    const { default: dayjs } = await import('dayjs');
    setActiveLocaleScope('user-auth');
    await setupI18n(createApp(rootComponent), { defaultLocale: 'zh-CN' });
    await loadLocaleMessages('en-US');
    expect(antdLocale.value.locale).toBe('en');
    expect(dayjs.locale()).toBe('en');
    await loadLocaleMessages('zh-CN');
    expect(antdLocale.value.locale).toBe('zh-cn');
    expect(dayjs.locale()).toBe('zh-cn');
  });
});
