import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import process from 'node:process';

import { createApp } from 'vue';

import { describe, expect, it, vi } from 'vitest';

import zhAuth from '../langs/zh-CN/user/auth.json';

const appRoot = process.cwd().endsWith('web-antd')
  ? process.cwd()
  : join(process.cwd(), 'apps/web-antd');
const authSources = [
  'layouts/user-auth.vue',
  'views/user/authentication/register.vue',
  'views/user/authentication/login.vue',
  'views/user/authentication/forget-password.vue',
  'views/user/authentication/legal-document.vue',
];
const usedKeys = new Set<string>([
  'user.auth.privacyPolicy',
  'user.auth.termsOfService',
]);
for (const path of authSources) {
  const source = readFileSync(join(appRoot, 'src', path), 'utf8');
  for (const match of source.matchAll(
    /\$t\(\s*['"](user\.auth\.[\w.-]+)['"]/g,
  )) {
    if (match[1]) usedKeys.add(match[1]);
  }
}

const routes = [
  ['/auth/register', 'Register'],
  ['/auth/login', 'Login'],
  ['/auth/forget-password', 'ForgetPassword'],
  ['/auth/legal/privacy', 'UserLegalPrivacy'],
  ['/auth/legal/terms', 'UserLegalTerms'],
] as const;
const expectedText = {
  'zh-CN': { signUp: '注册', privacyPolicy: '隐私政策' },
  'en-US': { signUp: 'Sign Up', privacyPolicy: 'Privacy Policy' },
} as const;

describe('user authentication route locale loading', () => {
  it.each([false, true])(
    'resolves auth text after refresh and language changes with hasToken=%s',
    async (hasToken) => {
      for (const [path, routeName] of routes) {
        // Each new module instance represents a fresh page load at this route.
        vi.resetModules();
        const { i18n, loadLocaleMessages, setActiveLocaleScope, setupI18n } =
          await import('../index');
        const { resolveLocaleScope } = await import('../locale-scope');
        const scope = resolveLocaleScope({
          endpoint: 'user',
          hasToken,
          isLoginRoute: routeName === 'Login',
          isPublicRoute: true,
          path,
          routeName,
        });
        expect(scope, path).toBe('user-auth');
        setActiveLocaleScope(scope);
        await setupI18n(createApp({}), { defaultLocale: 'zh-CN' });

        for (const language of ['zh-CN', 'en-US', 'zh-CN'] as const) {
          if (language !== 'zh-CN' || i18n.global.locale.value !== language) {
            await loadLocaleMessages(language);
          }

          for (const key of usedKeys) {
            expect(
              i18n.global.te(key, language),
              `${path}: ${language}: ${key}`,
            ).toBe(true);
            expect(i18n.global.t(key), `${path}: ${language}: ${key}`).not.toBe(
              key,
            );
          }
          for (const key of Object.keys(zhAuth)) {
            const fullKey = `user.auth.${key}`;
            expect(
              i18n.global.te(fullKey, language),
              `${path}: ${language}: ${fullKey}`,
            ).toBe(true);
          }
          expect(i18n.global.t('user.auth.signUp')).toBe(
            expectedText[language].signUp,
          );
          expect(i18n.global.t('user.auth.privacyPolicy')).toBe(
            expectedText[language].privacyPolicy,
          );
          expect(i18n.global.te('admin.auth.title', language)).toBe(false);
          expect(i18n.global.te('tenant.auth.title', language)).toBe(false);
          expect(i18n.global.te('user.order.title', language)).toBe(false);
        }
      }
    },
  );
});
