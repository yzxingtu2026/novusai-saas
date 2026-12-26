<script lang="ts" setup>
import type { MonitoringCallLogInfo, MonitoringScope } from '../api';

import { computed, ref, watch } from 'vue';

import { Drawer, Empty, Spin } from 'ant-design-vue';

import { getAIRuntimeRootCauseApi } from '#/api/admin/ai-runtime';
import { $t } from '#/locales';

import { getMonitoringCallLogDetail } from '../api';
import { isVisionCall } from './monitoring-call-log/monitoring-vision';
import MonitoringCallLogHero from './monitoring-call-log/MonitoringCallLogHero.vue';
import MonitoringCallLogOverviewCard from './monitoring-call-log/MonitoringCallLogOverviewCard.vue';
import MonitoringCallLogPayloadCard from './monitoring-call-log/MonitoringCallLogPayloadCard.vue';
import MonitoringCallLogRootCauseCard from './monitoring-call-log/MonitoringCallLogRootCauseCard.vue';
import MonitoringVisionDetail from './monitoring-call-log/MonitoringVisionDetail.vue';

defineOptions({ name: 'MonitoringCallLogDrawerShell' });

const props = defineProps<{
  i18nPrefix: string;
  logId: null | number;
  open: boolean;
  scope: MonitoringScope;
}>();

const emits = defineEmits<{ 'update:open': [value: boolean] }>();

const detail = ref<MonitoringCallLogInfo | null>(null);
const loading = ref(false);
const rootCauseLoading = ref(false);
const rootCausePayload = ref<null | Record<string, unknown>>(null);
let requestGeneration = 0;
let rootCauseGeneration = 0;

const drawerTitle = computed(() =>
  props.scope === 'admin'
    ? $t('admin.ai.callLog.detail.title')
    : $t('tenant.ai.callLog.detailTitle'),
);
const summaryDescription = computed(() => $t(`${props.i18nPrefix}.pageDesc`));
const requestDataLabel = computed(() =>
  props.scope === 'admin'
    ? $t('admin.ai.callLog.detail.requestData')
    : $t(`${props.i18nPrefix}.requestData`),
);
const responseDataLabel = computed(() =>
  props.scope === 'admin'
    ? $t('admin.ai.callLog.detail.responseData')
    : $t(`${props.i18nPrefix}.responseData`),
);

watch(
  () => [props.open, props.logId, props.scope] as const,
  async ([open, id, scope]) => {
    const generation = ++requestGeneration;
    rootCauseGeneration += 1;
    detail.value = null;
    rootCausePayload.value = null;
    rootCauseLoading.value = false;
    if (!open || !id) {
      loading.value = false;
      return;
    }
    loading.value = true;
    try {
      const nextDetail = await getMonitoringCallLogDetail(scope, id);
      if (!isCurrentRequest(generation, id, scope)) {
        return;
      }
      detail.value = nextDetail;
      if (isVisionCall(nextDetail)) return;
      await loadRootCause({
        generation,
        logId: id,
        scope,
        traceId: nextDetail.trace_id,
      });
    } catch {
      if (isCurrentRequest(generation, id, scope)) {
        detail.value = null;
        rootCausePayload.value = null;
      }
    } finally {
      if (generation === requestGeneration) {
        loading.value = false;
      }
    }
  },
  { immediate: true },
);

interface RootCauseRequest {
  generation: number;
  logId: number;
  scope: MonitoringScope;
  traceId?: null | string;
}

function isCurrentRequest(
  generation: number,
  logId: number,
  scope: MonitoringScope,
) {
  return (
    generation === requestGeneration &&
    props.open &&
    props.logId === logId &&
    props.scope === scope
  );
}

async function loadRootCause(request?: RootCauseRequest) {
  const generation = request?.generation ?? requestGeneration;
  const logId = request?.logId ?? props.logId;
  const scope = request?.scope ?? props.scope;
  const traceId = request?.traceId ?? detail.value?.trace_id;
  const rootGeneration = ++rootCauseGeneration;

  if (
    scope !== 'admin' ||
    !detail.value ||
    isVisionCall(detail.value) ||
    !logId ||
    !isCurrentRequest(generation, logId, scope)
  ) {
    if (rootGeneration === rootCauseGeneration) {
      rootCausePayload.value = null;
      rootCauseLoading.value = false;
    }
    return;
  }
  rootCauseLoading.value = true;
  try {
    const payload = (await getAIRuntimeRootCauseApi({
      call_log_id: logId,
      trace_id: traceId || undefined,
    })) as Record<string, unknown>;
    if (
      rootGeneration === rootCauseGeneration &&
      isCurrentRequest(generation, logId, scope)
    ) {
      rootCausePayload.value = payload;
    }
  } catch {
    if (
      rootGeneration === rootCauseGeneration &&
      isCurrentRequest(generation, logId, scope)
    ) {
      rootCausePayload.value = null;
    }
  } finally {
    if (rootGeneration === rootCauseGeneration) {
      rootCauseLoading.value = false;
    }
  }
}

function closeDrawer() {
  emits('update:open', false);
}
</script>

<template>
  <Drawer :open="open" :title="drawerTitle" width="860" @close="closeDrawer">
    <Spin :spinning="loading">
      <MonitoringVisionDetail
        v-if="detail && isVisionCall(detail)"
        :detail="detail"
        :i18n-prefix="i18nPrefix"
        :scope="scope"
      />
      <template v-else-if="detail">
        <MonitoringCallLogHero
          :detail="detail"
          :drawer-title="drawerTitle"
          :i18n-prefix="i18nPrefix"
          :scope="scope"
          :summary-description="summaryDescription"
        />
        <MonitoringCallLogOverviewCard
          :detail="detail"
          :drawer-title="drawerTitle"
          :i18n-prefix="i18nPrefix"
          :scope="scope"
        />
        <MonitoringCallLogRootCauseCard
          v-if="scope === 'admin'"
          :loading="rootCauseLoading"
          :payload="rootCausePayload"
          @refresh="loadRootCause"
        />

        <section
          v-if="detail.error_message"
          class="mt-4 rounded-2xl border border-destructive/30 bg-destructive/5 px-4 py-4 shadow-sm"
        >
          <div class="mb-2 text-sm font-semibold text-destructive">
            {{ $t(`${i18nPrefix}.errorMessage`) }}
          </div>
          <pre
            class="max-h-56 overflow-auto whitespace-pre-wrap rounded-xl border border-destructive/30 bg-background/80 p-3 font-mono text-xs leading-5 text-destructive"
            >{{ detail.error_message }}</pre
          >
        </section>

        <section class="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
          <MonitoringCallLogPayloadCard
            icon="lucide:arrow-up-right"
            :payload="detail.request_data"
            :title="requestDataLabel"
          />
          <MonitoringCallLogPayloadCard
            icon="lucide:arrow-down-left"
            :payload="detail.response_data"
            :title="responseDataLabel"
          />
        </section>
      </template>
      <Empty v-else class="py-16" />
    </Spin>
  </Drawer>
</template>
