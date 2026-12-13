import { createApp } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

const rootComponent = {};

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, reject, resolve };
}

describe('runtime locale requests', () => {
  beforeEach(() => vi.resetModules());

  it('keeps the latest same-language request when an older switch finishes last', async () => {
    const { i18n, loadLocaleMessages, setupI18n } = await import('../i18n');
    const en = deferred<Record<string, string>>();
    const enStarted = deferred<undefined>();
    const loadMessages = vi.fn((lang: string) => {
      if (lang === 'en-US') {
        enStarted.resolve(undefined);
        return en.promise;
      }
      return Promise.resolve({ current: '中文' });
    });
    await setupI18n(createApp(rootComponent), {
      defaultLocale: 'zh-CN',
      loadMessages,
    });

    const older = loadLocaleMessages('en-US');
    await enStarted.promise;
    const latest = loadLocaleMessages('zh-CN');
    await latest;
    expect(i18n.global.locale.value).toBe('zh-CN');

    en.resolve({ current: 'English' });
    await older;
    expect(loadMessages).toHaveBeenCalledTimes(3);
    expect(i18n.global.locale.value).toBe('zh-CN');
    expect(i18n.global.t('current')).toBe('中文');
    expect(document.documentElement.lang).toBe('zh-CN');
  });

  it('keeps merged messages when returning to an already loaded language', async () => {
    const { i18n, loadLocaleMessages, setupI18n } = await import('../i18n');
    await setupI18n(createApp(rootComponent), {
      defaultLocale: 'zh-CN',
      loadMessages: async () => ({ existing: '保留' }),
    });
    i18n.global.mergeLocaleMessage('zh-CN', { page: { title: '页面' } });

    await loadLocaleMessages('en-US');
    await loadLocaleMessages('zh-CN');

    expect(i18n.global.t('page.title')).toBe('页面');
    expect(i18n.global.t('existing')).toBe('保留');
  });

  it('retries failed loads without changing the active language', async () => {
    const { i18n, loadLocaleMessages, setupI18n } = await import('../i18n');
    const loadMessages = vi
      .fn()
      .mockResolvedValueOnce({ current: '中文' })
      .mockRejectedValueOnce(new Error('load failed'))
      .mockResolvedValueOnce({ current: 'English' });
    await setupI18n(createApp(rootComponent), {
      defaultLocale: 'zh-CN',
      loadMessages,
    });

    await expect(loadLocaleMessages('en-US')).rejects.toThrow('load failed');
    expect(i18n.global.locale.value).toBe('zh-CN');
    await loadLocaleMessages('en-US');
    expect(i18n.global.t('current')).toBe('English');
    expect(loadMessages).toHaveBeenCalledTimes(3);
  });
});
