<script setup lang="ts">
import type { PluginSlotItem } from '#/stores/plugin-slots';

import { computed, ref, watch } from 'vue';

const props = defineProps<{
  preferredTab?: string;
  tabs: PluginSlotItem[];
}>();
const activeTab = ref<string>('');

function tabKey(tab: { name: string; pluginName: string }): string {
  return `${tab.pluginName}-${tab.name}`;
}

const tabKeys = computed(() => props.tabs.map((tab) => tabKey(tab)));
const availablePreferredTab = computed(() =>
  props.preferredTab && tabKeys.value.includes(props.preferredTab)
    ? props.preferredTab
    : undefined,
);

watch(
  [tabKeys, availablePreferredTab],
  ([keys, preferredTab], previous) => {
    if (preferredTab && previous?.[1] !== preferredTab) {
      activeTab.value = preferredTab;
      return;
    }
    if (!keys.includes(activeTab.value)) {
      activeTab.value = preferredTab ?? keys[0] ?? '';
    }
  },
  { immediate: true },
);
</script>

<template>
  <template v-if="tabs.length > 0">
    <a-tabs v-model:active-key="activeTab" class="plugin-settings-tabs">
      <a-tab-pane
        v-for="tab in tabs"
        :key="tabKey(tab)"
        :tab="tab.title ?? tab.name"
      >
        <component :is="tab.component" v-if="tab.component" />
      </a-tab-pane>
    </a-tabs>
  </template>
</template>
