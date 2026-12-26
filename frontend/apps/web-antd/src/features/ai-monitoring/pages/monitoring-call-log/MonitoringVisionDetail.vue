<script lang="ts" setup>
import type { MonitoringCallLogInfo, MonitoringScope } from '../../api';

import { computed } from 'vue';

import { IconifyIcon } from '@vben/icons';

import { Tag } from 'ant-design-vue';

import { $t } from '#/locales';
import { formatDate } from '#/utils/common';

import {
  visionAccount,
  visionBatch,
  visionStatus,
  visionTrigger,
  visionUsage,
} from './monitoring-vision';

defineOptions({ name: 'MonitoringVisionDetail' });

const props = defineProps<{
  detail: MonitoringCallLogInfo;
  i18nPrefix: string;
  scope: MonitoringScope;
}>();

const status = computed(() => visionStatus(props.detail, props.i18nPrefix));
const trigger = computed(() => visionTrigger(props.detail));
const batch = computed(() => visionBatch(props.detail));
const account = computed(() => visionAccount(props.detail));
const usage = computed(() => visionUsage(props.detail, props.i18nPrefix));
const metrics = computed(() => [
  { key: 'inputTokens', value: usage.value.input },
  { key: 'outputTokens', value: usage.value.output },
  { key: 'totalTokens', value: usage.value.total },
  { key: 'cost', value: usage.value.cost },
]);
</script>

<template>
  <section class="space-y-5 [overflow-wrap:anywhere]">
    <header class="rounded-2xl border border-border/70 bg-card p-4">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h3 class="flex items-center gap-2 text-base font-semibold">
          <IconifyIcon
            icon="lucide:scan-eye"
            class="size-5 shrink-0 text-primary"
          />
          {{ $t(`${i18nPrefix}.vision.title`) }}
        </h3>
        <Tag :color="status.color">{{ status.label }}</Tag>
      </div>
      <p v-if="status.explanation" class="mt-3 text-sm leading-6">
        {{ status.explanation }}
      </p>
      <div
        class="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground"
      >
        <span>#{{ detail.id }}</span>
        <time :datetime="detail.created_at">{{
          formatDate(detail.created_at)
        }}</time>
        <span v-if="detail.latency_ms != null">
          {{ $t(`${i18nPrefix}.vision.duration`) }} {{ detail.latency_ms }} ms
        </span>
      </div>
    </header>

    <dl class="grid grid-cols-1 gap-x-5 gap-y-4 px-1 text-sm sm:grid-cols-2">
      <div v-if="batch">
        <dt class="text-xs text-muted-foreground">
          {{ $t(`${i18nPrefix}.vision.batch`) }}
        </dt>
        <dd class="mt-1 font-medium">#{{ batch }}</dd>
      </div>
      <div>
        <dt class="text-xs text-muted-foreground">
          {{ $t(`${i18nPrefix}.vision.triggerLabel`) }}
        </dt>
        <dd class="mt-1 font-medium">
          {{ $t(`${i18nPrefix}.vision.trigger.${trigger}`) }}
        </dd>
      </div>
      <div>
        <dt class="text-xs text-muted-foreground">
          {{
            $t(
              `${i18nPrefix}.vision.${trigger === 'automatic' ? 'enabledBy' : 'initiatedBy'}`,
            )
          }}
        </dt>
        <dd class="mt-1 font-medium">
          {{ account?.name || $t(`${i18nPrefix}.vision.notRecorded`) }}
          <span
            v-if="account?.username"
            class="ml-1 text-xs text-muted-foreground"
            >{{ account.username }}</span
          >
        </dd>
      </div>
      <div
        v-if="
          scope === 'admin' && detail.tenant_name && detail.tenant_name !== '-'
        "
      >
        <dt class="text-xs text-muted-foreground">
          {{ $t(`${i18nPrefix}.tenantName`) }}
        </dt>
        <dd class="mt-1 font-medium">{{ detail.tenant_name }}</dd>
      </div>
      <div v-if="detail.model_name && detail.model_name !== '-'">
        <dt class="text-xs text-muted-foreground">
          {{ $t(`${i18nPrefix}.modelName`) }}
        </dt>
        <dd class="mt-1 font-medium">{{ detail.model_name }}</dd>
      </div>
      <div v-if="detail.provider_name && detail.provider_name !== '-'">
        <dt class="text-xs text-muted-foreground">
          {{ $t(`${i18nPrefix}.providerName`) }}
        </dt>
        <dd class="mt-1 font-medium">{{ detail.provider_name }}</dd>
      </div>
    </dl>

    <dl
      class="grid grid-cols-2 gap-3 rounded-2xl border border-border/70 bg-muted/30 p-4 sm:grid-cols-4"
    >
      <div v-for="metric in metrics" :key="metric.key">
        <dt class="text-xs text-muted-foreground">
          {{ $t(`${i18nPrefix}.${metric.key}`) }}
        </dt>
        <dd class="mt-1 font-semibold tabular-nums">{{ metric.value }}</dd>
      </div>
    </dl>
  </section>
</template>
