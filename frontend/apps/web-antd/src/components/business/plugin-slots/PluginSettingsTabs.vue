<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import { usePluginSlotsStore } from '#/stores/plugin-slots';

const props = withDefaults(defineProps<{ excludeNames?: string[] }>(), {
  excludeNames: () => [],
});
const slotsStore = usePluginSlotsStore();
const visibleTabs = computed(() =>
  slotsStore.settingsTabs.filter(
    (tab) => !props.excludeNames.includes(tab.name),
  ),
);
const activeTab = ref<string>('');

function tabKey(tab: { name: string; pluginName: string }): string {
  return `${tab.pluginName}-${tab.name}`;
}

watch(
  visibleTabs,
  (tabs) => {
    if (tabs.length === 0) {
      activeTab.value = '';
      return;
    }
    const existing = tabs.some((tab) => tabKey(tab) === activeTab.value);
    if (!existing) {
      activeTab.value = tabKey(tabs[0]!);
    }
  },
  { deep: true, immediate: true },
);
</script>

<template>
  <template v-if="visibleTabs.length > 0">
    <a-tabs v-model:active-key="activeTab" class="plugin-settings-tabs">
      <a-tab-pane
        v-for="tab in visibleTabs"
        :key="tabKey(tab)"
        :tab="tab.title ?? tab.name"
      >
        <component :is="tab.component" v-if="tab.component" />
      </a-tab-pane>
    </a-tabs>
  </template>
</template>
