<script lang="ts" setup>
import { computed } from 'vue';

import { useAntdDesignTokens } from '@vben/hooks';
import { CheckUpdates } from '@vben/layouts';
import { preferences, usePreferences } from '@vben/preferences';

import { App, ConfigProvider, theme } from 'ant-design-vue';

import AppErrorBoundary from '#/components/AppErrorBoundary.vue';
import { antdLocale } from '#/locales';
import IdentityDetailDrawer from '#/views/_shared/identity/IdentityDetailDrawer.vue';

defineOptions({ name: 'App' });

const { isDark } = usePreferences();
const { tokens } = useAntdDesignTokens();

const tokenTheme = computed(() => {
  const algorithm = isDark.value
    ? [theme.darkAlgorithm]
    : [theme.defaultAlgorithm];

  // antd 紧凑模式算法
  if (preferences.app.compact) {
    algorithm.push(theme.compactAlgorithm);
  }

  return {
    algorithm,
    token: tokens,
  };
});
</script>

<template>
  <ConfigProvider :locale="antdLocale" :theme="tokenTheme">
    <App>
      <AppErrorBoundary>
        <RouterView />
        <CheckUpdates
          v-if="
            preferences.app.enableCheckUpdates && $route.name !== 'Maintenance'
          "
          :check-updates-interval="preferences.app.checkUpdatesInterval"
        />
        <IdentityDetailDrawer />
      </AppErrorBoundary>
    </App>
  </ConfigProvider>
</template>
