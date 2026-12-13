// Test type: behavioral
// Verifies: shared and endpoint-specific labels resolve in their real locale scopes.
import { createApp } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

describe('cross-scope translation regressions', () => {
  beforeEach(() => {
    vi.resetModules();
  });

  it.each([
    {
      locale: 'zh-CN',
      adminEdit: '编辑管理员',
      adminEnabled: '已启用',
      enable: '启用',
      disable: '禁用',
    },
    {
      locale: 'en-US',
      adminEdit: 'Edit Admin',
      adminEnabled: 'Enabled',
      enable: 'Enable',
      disable: 'Disable',
    },
  ] as const)(
    'loads platform admin and shared labels at cold start in $locale',
    async (expected) => {
      const { i18n, setActiveLocaleScope, setupI18n } =
        await import('../index');

      setActiveLocaleScope('admin');
      await setupI18n(createApp({}), {
        defaultLocale: expected.locale,
        missingWarn: false,
      });

      expect(i18n.global.t('admin.system.admin.edit')).toBe(expected.adminEdit);
      expect(i18n.global.t('admin.common.enabled')).toBe(expected.adminEnabled);
      expect(i18n.global.t('common.enable')).toBe(expected.enable);
      expect(i18n.global.t('common.disable')).toBe(expected.disable);
    },
  );

  it.each([
    { locale: 'zh-CN', enable: '启用', disable: '禁用' },
    { locale: 'en-US', enable: 'Enable', disable: 'Disable' },
  ] as const)(
    'loads shared status actions at tenant cold start in $locale',
    async (expected) => {
      const { i18n, setActiveLocaleScope, setupI18n } =
        await import('../index');

      setActiveLocaleScope('tenant');
      await setupI18n(createApp({}), {
        defaultLocale: expected.locale,
        missingWarn: false,
      });

      expect(i18n.global.t('common.enable')).toBe(expected.enable);
      expect(i18n.global.t('common.disable')).toBe(expected.disable);
      expect(i18n.global.t('admin.common.enable')).toBe('admin.common.enable');
      expect(i18n.global.t('admin.common.disable')).toBe(
        'admin.common.disable',
      );
    },
  );
});
