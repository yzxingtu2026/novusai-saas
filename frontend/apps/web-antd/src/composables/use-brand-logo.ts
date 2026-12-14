import type { BrandConfig } from '#/api/public/config';

import { computed, ref, watch } from 'vue';

import { preferences } from '@vben/preferences';

/**
 * Only try the current brand's distinct URLs. A hidden/desktop copy of the same
 * logo may report an old error after its mobile counterpart already retried.
 */
export function useBrandLogo(brand?: () => BrandConfig | null | undefined) {
  const isDark = computed(() =>
    preferences.theme?.mode === 'auto'
      ? document.documentElement.classList.contains('dark')
      : preferences.theme?.mode === 'dark',
  );
  const normal = computed(() => {
    const active = brand?.();
    return (active ? active.logo : preferences.logo.source) || '';
  });
  const dark = computed(() => {
    const active = brand?.();
    return (active ? active.logoDark : preferences.logo.sourceDark) || '';
  });
  const failed = ref<string[]>([]);
  watch([normal, dark, isDark], () => {
    failed.value = [];
  });
  const logo = computed(() => {
    const attempts = failed.value;
    const src = [isDark.value && dark.value, normal.value].find(
      (url): url is string => !!url && !attempts.includes(url),
    );
    if (!src) return;
    return {
      alt: '',
      onError: () => {
        if (!attempts.includes(src)) attempts.push(src);
      },
      src,
    };
  });

  return { logo, logoFailed: computed(() => failed.value.length > 0) };
}
