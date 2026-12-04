<script setup lang="ts">
import { ref, watch } from 'vue';

import { usePluginSlotsStore } from '#/stores/plugin-slots';

const props = defineProps<{ preferredTab?: string }>();
const slotsStore = usePluginSlotsStore();
const activeTab = ref<string>('');

function tabKey(tab: { name: string; pluginName: string }): string {
  return `${tab.pluginName}-${tab.name}`;
}

watch(
  () => [slotsStore.settingsTabs, props.preferredTab] as const,
  ([tabs, preferredTab], previous) => {
    if (tabs.length === 0) {
      activeTab.value = '';
      return;
    }
    const keys = tabs.map((tab) => tabKey(tab));
    const preferred = preferredTab && keys.includes(preferredTab);
    if (preferred && previous?.[1] !== preferredTab) {
      activeTab.value = preferredTab;
      return;
    }
    const existing = keys.includes(activeTab.value);
    if (!existing) {
      activeTab.value = preferred ? preferredTab : keys[0]!;
    }
  },
  { deep: true, immediate: true },
);
</script>

<template>
  <template v-if="slotsStore.settingsTabs.length > 0">
    <a-tabs v-model:active-key="activeTab" class="plugin-settings-tabs">
      <a-tab-pane
        v-for="tab in slotsStore.settingsTabs"
        :key="tabKey(tab)"
        :tab="tab.title ?? tab.name"
      >
        <component :is="tab.component" v-if="tab.component" />
      </a-tab-pane>
    </a-tabs>
  </template>
</template>
