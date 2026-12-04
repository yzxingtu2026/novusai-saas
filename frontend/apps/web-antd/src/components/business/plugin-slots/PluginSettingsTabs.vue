<script setup lang="ts">
import type { PluginSlotItem } from '#/stores/plugin-slots';

import { computed } from 'vue';

import { WECOM_ADMIN_LOGIN_PLUGIN } from '#/features/wecom-admin-login/settings-navigation';

const props = defineProps<{
  preferredTab?: string;
  tabs: PluginSlotItem[];
}>();
const emit = defineEmits<{ select: [key: string] }>();

function tabKey(tab: { name: string; pluginName: string }): string {
  return `${tab.pluginName}-${tab.name}`;
}

const tabKeys = computed(() => props.tabs.map((tab) => tabKey(tab)));
const activeTab = computed(() =>
  props.preferredTab && tabKeys.value.includes(props.preferredTab)
    ? props.preferredTab
    : (tabKeys.value[0] ?? ''),
);
</script>

<template>
  <template v-if="tabs.length > 0">
    <a-tabs
      :active-key="activeTab"
      class="plugin-settings-tabs"
      @update:active-key="emit('select', String($event))"
    >
      <a-tab-pane
        v-for="tab in tabs"
        :key="tabKey(tab)"
        :tab="tab.title ?? tab.name"
      >
        <component
          :is="tab.component"
          v-if="
            tab.component &&
            (tab.pluginName !== WECOM_ADMIN_LOGIN_PLUGIN ||
              tabKey(tab) === activeTab)
          "
        />
      </a-tab-pane>
    </a-tabs>
  </template>
</template>
