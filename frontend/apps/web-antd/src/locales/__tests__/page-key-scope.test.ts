/* eslint-disable vue/one-component-per-file -- each locale scope needs an isolated test app */
import type { LocaleScope } from '../locale-file-scope';

import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import process from 'node:process';

import { createApp } from 'vue';

import { describe, expect, it, vi } from 'vitest';

const endpoints = ['admin', 'tenant', 'user'] as const;
const languages = ['zh-CN', 'en-US'] as const;

function staticPageKeys(endpoint: string): string[] {
  const appRoot = process.cwd().endsWith('web-antd')
    ? process.cwd()
    : join(process.cwd(), 'apps/web-antd');
  const root = join(appRoot, 'src/views', endpoint);
  const keys = new Set<string>();
  const scan = (directory: string) => {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      if (entry.name === '__tests__') continue;
      if (endpoint === 'tenant' && entry.name === 'impersonate.vue') continue;
      const path = `${directory}/${entry.name}`;
      if (entry.isDirectory()) {
        scan(path);
      } else if (/\.(?:ts|vue)$/.test(entry.name)) {
        const source = readFileSync(path, 'utf8');
        for (const match of source.matchAll(/\$t\(\s*['"]([\w.-]+)['"]/g)) {
          if (match[1]) keys.add(match[1]);
        }
      }
    }
  };
  scan(root);
  return [...keys]
    .filter((key) => {
      // #222 owns the platform knowledge-base chunk strategy references.
      return !(
        endpoint === 'admin' &&
        key.startsWith('tenant.knowledgeBase.field.chunkStrategy')
      );
    })
    .toSorted();
}

describe('page translations in the route locale scope', () => {
  it.each(endpoints)(
    'resolves static %s page keys in both languages',
    async (endpoint) => {
      const keys = staticPageKeys(endpoint);
      expect(keys.length).toBeGreaterThan(0);

      for (const language of languages) {
        vi.resetModules();
        const { i18n, setActiveLocaleScope, setupI18n } =
          await import('../index');
        setActiveLocaleScope(endpoint as LocaleScope);
        await setupI18n(createApp({}), { defaultLocale: language });

        const missing = keys.filter((key) => !i18n.global.te(key, language));
        expect(missing).toEqual([]);
      }
    },
  );

  it('keeps member status, plugin dialogs and attachment details available in their real scopes', async () => {
    const expected = {
      admin: [
        'admin.system.attachment.businessType',
        'admin.system.attachment.businessId',
        'admin.plugin.progress.step.npm',
        'admin.plugin.progress.step.cleanup_npm',
        'admin.plugin.messages.upgradeFailed',
        'admin.ai.skillRegistry.sourceLocked',
        'admin.ai.skillRegistry.upgradeAll',
        'admin.system.periodicTask.scopeHelp',
        'admin.system.taskLog.traceId',
        'admin.system.codegen.generate.noPreview',
        'admin.system.codegen.wysiwyg.action.clone',
        'admin.tenant.adminPanel.createSuccess',
        'common.optional',
      ],
      tenant: [
        'shared.memberPanel.form.editTitle',
        'shared.memberPanel.form.messages.resetPasswordSuccess',
        'shared.memberPanel.item.disabled',
        'tenant.system.user.status',
      ],
    } as const;

    for (const [endpoint, keys] of Object.entries(expected)) {
      for (const language of languages) {
        vi.resetModules();
        const { i18n, setActiveLocaleScope, setupI18n } =
          await import('../index');
        setActiveLocaleScope(endpoint as LocaleScope);
        await setupI18n(createApp({}), { defaultLocale: language });
        for (const key of keys) {
          expect(i18n.global.te(key, language), `${language}: ${key}`).toBe(
            true,
          );
          expect(i18n.global.t(key)).not.toBe(key);
        }
      }
    }
  });

  it('resolves tenant impersonation text in its dedicated public scope', async () => {
    for (const language of languages) {
      vi.resetModules();
      const { i18n, setActiveLocaleScope, setupI18n } =
        await import('../index');
      setActiveLocaleScope('tenant-impersonate');
      await setupI18n(createApp({}), { defaultLocale: language });
      expect(i18n.global.te('tenant.impersonate.invalidLink', language)).toBe(
        true,
      );
      expect(i18n.global.te('tenant.dashboard.title', language)).toBe(false);
    }
  });
});
