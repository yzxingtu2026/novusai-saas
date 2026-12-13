import type { Locale } from 'ant-design-vue/es/locale';

import type { App } from 'vue';

import type { LocaleSetupOptions, SupportedLanguagesType } from '@vben/locales';

import type { LocaleScope } from './locale-file-scope';

import { ref, watch } from 'vue';

import {
  $t,
  $te,
  setupI18n as coreSetup,
  i18n,
  loadLocaleMessages,
  loadLocalesMapFromDir,
} from '@vben/locales';
import { preferences } from '@vben/preferences';

import antdEnLocale from 'ant-design-vue/es/locale/en_US';
import antdDefaultLocale from 'ant-design-vue/es/locale/zh_CN';
import dayjs from 'dayjs';

import { selectLocaleModules } from './locale-file-scope';

const antdLocale = ref<Locale>(antdDefaultLocale);

/**
 * 加载所有语言包文件
 * 支持嵌套目录结构：./langs/{lang}/{endpoint}/{module}.json
 */
const modules = import.meta.glob('./langs/**/*.json');

const localePathPattern = /\.\/langs\/([^/]+)\/(.+)\.json$/;
const localeScopes: LocaleScope[] = [
  'base',
  'public',
  'admin-auth',
  'admin',
  'tenant-auth',
  'tenant-impersonate',
  'tenant',
  'user-auth',
  'user',
];

const scopedLocaleMaps = Object.fromEntries(
  localeScopes.map((scope) => [
    scope,
    loadLocalesMapFromDir(
      localePathPattern,
      selectLocaleModules(modules, scope),
    ),
  ]),
) as Record<LocaleScope, ReturnType<typeof loadLocalesMapFromDir>>;

let activeLocaleScope: LocaleScope = 'base';
const loadedLocaleScopes = new Map<string, Set<LocaleScope>>();
const pendingLocaleScopes = new Map<
  string,
  Promise<Record<string, any> | undefined>
>();

function getLocaleScopeKey(locale: string, scope: LocaleScope): string {
  return `${locale}:${scope}`;
}

async function loadLocaleScopeMessages(
  locale: SupportedLanguagesType,
  scope: LocaleScope,
): Promise<Record<string, any> | undefined> {
  const key = getLocaleScopeKey(locale, scope);
  const pending = pendingLocaleScopes.get(key);
  if (pending) {
    return pending;
  }

  const loading = scopedLocaleMaps[scope][locale]?.().then(
    (messages) => messages?.default as Record<string, any> | undefined,
  );
  if (!loading) {
    return undefined;
  }

  pendingLocaleScopes.set(key, loading);
  try {
    return await loading;
  } finally {
    pendingLocaleScopes.delete(key);
  }
}

export function setActiveLocaleScope(scope: LocaleScope): void {
  activeLocaleScope = scope;
}

export async function ensureLocaleScope(
  locale: SupportedLanguagesType,
  scope: LocaleScope,
): Promise<void> {
  const loaded = loadedLocaleScopes.get(locale);
  if (loaded?.has(scope)) {
    return;
  }

  const messages = await loadLocaleScopeMessages(locale, scope);
  if (messages) {
    i18n.global.mergeLocaleMessage(locale, messages);
  }

  const nextLoaded = loadedLocaleScopes.get(locale) ?? new Set<LocaleScope>();
  nextLoaded.add(scope);
  loadedLocaleScopes.set(locale, nextLoaded);
}
/**
 * 加载应用特有的语言包
 * 这里也可以改造为从服务端获取翻译数据
 * @param lang
 */
async function loadMessages(lang: SupportedLanguagesType) {
  // Only fetch missing dictionaries. Navigation may change during an import.
  await Promise.all([
    ensureLocaleScope(lang, 'base'),
    ensureLocaleScope(lang, activeLocaleScope),
    prepareThirdPartyLocale(lang),
  ]);
  while (!loadedLocaleScopes.get(lang)?.has(activeLocaleScope)) {
    await ensureLocaleScope(lang, activeLocaleScope);
  }
  // ensureLocaleScope already merged the messages before marking them loaded.
  return undefined;
}

/**
 * 预载第三方组件库语言包，不修改正在显示的语言
 * @param lang
 */
async function prepareThirdPartyLocale(lang: SupportedLanguagesType) {
  switch (lang) {
    case 'en-US': {
      await import('dayjs/locale/en');
      break;
    }
    case 'zh-CN': {
      await import('dayjs/locale/zh-cn');
      break;
    }
  }
}

function applyThirdPartyLocale(lang: string) {
  switch (lang) {
    case 'en-US': {
      antdLocale.value = antdEnLocale;
      dayjs.locale('en');
      break;
    }
    case 'zh-CN': {
      antdLocale.value = antdDefaultLocale;
      dayjs.locale('zh-cn');
      break;
    }
  }
}

// Shared widgets call @vben/locales directly. Follow the committed language
// whichever entry point requested it, including initial app setup.
watch(i18n.global.locale, applyThirdPartyLocale, { flush: 'sync' });

async function setupI18n(app: App, options: LocaleSetupOptions = {}) {
  await coreSetup(app, {
    defaultLocale: preferences.app.locale,
    loadMessages,
    missingWarn: !import.meta.env.PROD,
    ...options,
  });
}

export { $t, $te, antdLocale, i18n, loadLocaleMessages, setupI18n };
export type { LocaleScope };
