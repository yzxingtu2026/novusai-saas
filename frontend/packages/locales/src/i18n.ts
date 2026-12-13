import type { App } from 'vue';
import type { Locale } from 'vue-i18n';

import type {
  ImportLocaleFn,
  LoadMessageFn,
  LocaleSetupOptions,
  SupportedLanguagesType,
} from './typing';

import { createI18n } from 'vue-i18n';

import { useSimpleLocale } from '@vben-core/composables';

const i18n = createI18n({
  globalInjection: true,
  legacy: false,
  locale: '',
  messages: {},
  fallbackLocale: false,
  silentFallbackWarn: true,
  silentTranslationWarn: true,
});

const modules = import.meta.glob('./langs/**/*.json');

const { setSimpleLocale } = useSimpleLocale();

const localesMap = loadLocalesMapFromDir(
  /\.\/langs\/([^/]+)\/(.*)\.json$/,
  modules,
);
let loadMessages: LoadMessageFn;
let latestLocaleRequest = 0;

/**
 * Load locale modules
 * @param modules
 */
function loadLocalesMap(modules: Record<string, () => Promise<unknown>>) {
  const localesMap: Record<Locale, ImportLocaleFn> = {};

  for (const [path, loadLocale] of Object.entries(modules)) {
    const key = path.match(/([\w-]*)\.(json)/)?.[1];
    if (key) {
      localesMap[key] = loadLocale as ImportLocaleFn;
    }
  }
  return localesMap;
}

/**
 * Load locale modules with directory structure
 * @param regexp - Regular expression to match language and file names
 * @param modules - The modules object containing paths and import functions
 * @returns A map of locales to their corresponding import functions
 */
function loadLocalesMapFromDir(
  regexp: RegExp,
  modules: Record<string, () => Promise<unknown>>,
): Record<Locale, ImportLocaleFn> {
  const localesRaw: Record<Locale, Record<string, () => Promise<unknown>>> = {};
  const localesMap: Record<Locale, ImportLocaleFn> = {};

  // Iterate over the modules to extract language and file names / 遍历 glob 提取语言与文件名
  for (const path in modules) {
    const match = path.match(regexp);
    if (match) {
      const [_, locale, fileName] = match;
      if (locale && fileName) {
        if (!localesRaw[locale]) {
          localesRaw[locale] = {};
        }
        if (modules[path]) {
          localesRaw[locale][fileName] = modules[path];
        }
      }
    }
  }

  // Helper function to set nested object value / 按路径写入嵌套 messages
  const setNestedValue = (
    obj: Record<string, any>,
    path: string,
    value: any,
  ) => {
    const keys = path.split('/');
    let current = obj;
    for (let i = 0; i < keys.length - 1; i++) {
      const key = keys[i];
      if (!key) {
        continue;
      }
      if (!current[key]) {
        current[key] = {};
      }
      current = current[key];
    }
    const lastKey = keys[keys.length - 1];
    if (!lastKey) {
      return;
    }
    // Merge if both are objects, otherwise assign
    if (
      current[lastKey] &&
      typeof current[lastKey] === 'object' &&
      typeof value === 'object'
    ) {
      Object.assign(current[lastKey], value);
    } else {
      current[lastKey] = value;
    }
  };

  // Convert raw locale data into async import functions / 组装按语言懒加载函数
  for (const [locale, files] of Object.entries(localesRaw)) {
    localesMap[locale] = async () => {
      const messages: Record<string, any> = {};
      const loadedFiles = await Promise.all(
        Object.entries(files).map(async ([fileName, importFn]) => ({
          content: ((await importFn()) as any)?.default,
          fileName,
        })),
      );
      for (const { content, fileName } of loadedFiles) {
        // Build nested structure from path / 由文件路径拼嵌套 key
        // e.g., 'admin/tenant' creates { admin: { tenant: {...content} } } / 例：admin/tenant → 嵌套对象
        setNestedValue(messages, fileName, content);
      }
      return { default: messages };
    };
  }

  return localesMap;
}

/**
 * Set i18n language
 * @param locale
 */
function setI18nLanguage(locale: Locale) {
  i18n.global.locale.value = locale;

  document?.querySelector('html')?.setAttribute('lang', locale);
}

async function setupI18n(app: App, options: LocaleSetupOptions = {}) {
  const { defaultLocale = 'zh-CN' } = options;
  // app可以自行扩展一些第三方库和组件库的国际化
  loadMessages = options.loadMessages || (async () => ({}));
  app.use(i18n);
  await loadLocaleMessages(defaultLocale);

  // 在控制台打印警告 / Log missing dotted keys when enabled
  i18n.global.setMissingHandler((locale, key) => {
    if (options.missingWarn && key.includes('.')) {
      console.warn(
        `[intlify] Not found '${key}' key in '${locale}' locale messages.`,
      );
    }
  });
}

/**
 * Load locale messages
 * @param lang
 */
async function loadLocaleMessages(lang: SupportedLanguagesType) {
  const request = ++latestLocaleRequest;
  const message = await localesMap[lang]?.();

  if (message?.default) {
    i18n.global.mergeLocaleMessage(lang, message.default);
  }

  const mergeMessage = await loadMessages(lang);
  if (mergeMessage) {
    i18n.global.mergeLocaleMessage(lang, mergeMessage);
  }

  // Older requests may finish loading their dictionaries, but cannot activate.
  if (request !== latestLocaleRequest) {
    return;
  }

  setSimpleLocale(lang);
  return setI18nLanguage(lang);
}

export {
  i18n,
  loadLocaleMessages,
  loadLocalesMap,
  loadLocalesMapFromDir,
  setupI18n,
};
