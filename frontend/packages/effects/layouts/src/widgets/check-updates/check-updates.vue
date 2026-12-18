<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue';

import { $t } from '@vben/locales';

import { useVbenModal } from '@vben-core/popup-ui';

import { createVersionMonitor } from './version-monitor';

interface Props {
  // 轮询时间，分钟 / Poll interval in minutes
  checkUpdatesInterval?: number;
  // 检查更新的地址 / Version probe URL (HEAD)
  checkUpdateUrl?: string;
}

defineOptions({ name: 'CheckUpdates' });

const props = withDefaults(defineProps<Props>(), {
  checkUpdatesInterval: 1,
  checkUpdateUrl: import.meta.env.BASE_URL || '/',
});

const [UpdateNoticeModal, modalApi] = useVbenModal({
  closable: false,
  closeOnPressEscape: false,
  closeOnClickModal: false,
  onCancel() {
    monitor.defer();
    void modalApi.close();
  },
  onConfirm() {
    monitor.confirm();
  },
});

const monitor = createVersionMonitor(
  props.checkUpdateUrl,
  props.checkUpdatesInterval,
  () => modalApi.open(),
  () => window.location.reload(),
);

onMounted(monitor.start);
onUnmounted(monitor.stop);
</script>

<template>
  <UpdateNoticeModal
    :cancel-text="$t('ui.widgets.checkUpdatesLater')"
    :confirm-text="$t('ui.widgets.checkUpdatesSavedAndRefresh')"
    :fullscreen-button="false"
    :title="$t('ui.widgets.checkUpdatesTitle')"
    centered
    content-class="px-8 min-h-10"
    footer-class="border-none mb-3 mr-3"
    header-class="border-none"
  >
    {{ $t('ui.widgets.checkUpdatesDescription') }}
  </UpdateNoticeModal>
</template>
