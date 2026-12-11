import type { Locale } from 'ant-design-vue/es/locale';

import type { App } from 'vue';

import type { LocaleSetupOptions, SupportedLanguagesType } from '@vben/locales';

import type { LocaleScope } from './locale-file-scope';

import { ref } from 'vue';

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

function mergeLocaleMessages(
  target: Record<string, any>,
  source: Record<string, any>,
) {
  for (const [key, value] of Object.entries(source)) {
    const targetValue = target[key];
    if (
      targetValue &&
      typeof targetValue === 'object' &&
      !Array.isArray(targetValue) &&
      value &&
      typeof value === 'object' &&
      !Array.isArray(value)
    ) {
      mergeLocaleMessages(targetValue, value);
    } else {
      target[key] = value;
    }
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
  const previouslyLoaded = loadedLocaleScopes.get(lang) ?? new Set();
  const scopeCandidates: LocaleScope[] = [
    'base',
    activeLocaleScope,
    ...previouslyLoaded,
  ];
  const scopes = scopeCandidates.filter(
    (scope, index) => scopeCandidates.indexOf(scope) === index,
  );
  const [scopeMessages] = await Promise.all([
    Promise.all(
      scopes.map(async (scope) => ({
        messages: await loadLocaleScopeMessages(lang, scope),
        scope,
      })),
    ),
    loadThirdPartyMessage(lang),
  ]);

  const messages: Record<string, any> = {};
  for (const { messages: scopeMessage, scope } of scopeMessages) {
    if (scopeMessage) {
      mergeLocaleMessages(messages, scopeMessage);
    }
    previouslyLoaded.add(scope);
  }
  loadedLocaleScopes.set(lang, previouslyLoaded);
  return messages;
}

/**
 * 加载第三方组件库的语言包
 * @param lang
 */
async function loadThirdPartyMessage(lang: SupportedLanguagesType) {
  await Promise.all([loadAntdLocale(lang), loadDayjsLocale(lang)]);
}

/**
 * 加载dayjs的语言包
 * @param lang
 */
async function loadDayjsLocale(lang: SupportedLanguagesType) {
  let localeName: 'en' | 'zh-cn';
  switch (lang) {
    case 'en-US': {
      await import('dayjs/locale/en');
      localeName = 'en';
      break;
    }
    case 'zh-CN': {
      await import('dayjs/locale/zh-cn');
      localeName = 'zh-cn';
      break;
    }
    // 默认使用英语 / Default to English
    default: {
      await import('dayjs/locale/en');
      localeName = 'en';
    }
  }
  dayjs.locale(localeName);
}

/**
 * 加载antd的语言包
 * @param lang
 */
async function loadAntdLocale(lang: SupportedLanguagesType) {
  switch (lang) {
    case 'en-US': {
      antdLocale.value = antdEnLocale;
      break;
    }
    case 'zh-CN': {
      antdLocale.value = antdDefaultLocale;
      break;
    }
  }
}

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
