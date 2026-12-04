import type { Ref } from 'vue';

import type { WecomLoginSettingsSide } from '#/features/wecom-admin-login/settings-navigation';

import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import {
  PLUGIN_SETTINGS_GROUP,
  PLUGIN_SETTINGS_TAB_QUERY_KEY,
  WECOM_ADMIN_LOGIN_PLUGIN,
  WECOM_LOGIN_SETTINGS,
} from '#/features/wecom-admin-login/settings-navigation';
import { $t as t } from '#/locales';
import { usePluginSlotsStore } from '#/stores/plugin-slots';
import { useAccess } from '#/utils/access';

export function useConfigPluginSettings(
  side: WecomLoginSettingsSide,
  activeGroup: Ref<string>,
) {
  const settings = WECOM_LOGIN_SETTINGS[side];
  const route = useRoute();
  const router = useRouter();
  const slots = usePluginSlotsStore();
  const { hasAccessByCodes } = useAccess();
  const canReadConfigGroups = computed(() =>
    hasAccessByCodes([settings.configAccessCode]),
  );
  const pluginSettingsTabs = computed(() =>
    slots.settingsTabs.filter((tab) => {
      if (
        !tab.component ||
        (tab.scope && !['both', side].includes(tab.scope))
      ) {
        return false;
      }
      if (tab.pluginName === WECOM_ADMIN_LOGIN_PLUGIN) {
        return (
          tab.name === settings.tab && hasAccessByCodes(settings.accessCodes)
        );
      }
      return canReadConfigGroups.value;
    }),
  );
  const hasPluginSettings = computed(() => pluginSettingsTabs.value.length > 0);
  const isPluginSettingsGroup = computed(
    () => activeGroup.value === PLUGIN_SETTINGS_GROUP,
  );
  const pluginSettingsNavItem = computed(() => ({
    code: PLUGIN_SETTINGS_GROUP,
    displayDesc: '',
    displayName: t('shared.config.page.plugin_settings'),
    icon: 'lucide:puzzle',
  }));
  function selectPluginSettingsTab(key: string) {
    return router.replace({
      hash: route.hash,
      path: route.path,
      query: { ...route.query, [PLUGIN_SETTINGS_TAB_QUERY_KEY]: key },
    });
  }

  return {
    canReadConfigGroups,
    hasPluginSettings,
    isPluginSettingsGroup,
    pluginSettingsNavItem,
    pluginSettingsTabs,
    selectPluginSettingsTab,
  };
}
