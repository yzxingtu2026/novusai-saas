<script setup lang="ts">
import type { EdgeHttpsInfo, ManagedHttpsInfo } from '#/types/domain';

import { computed } from 'vue';

import { Tag } from 'ant-design-vue';

import { $t } from '#/locales';
import { formatDate } from '#/utils/common';
import {
  getEdgeHttpsPresentation,
  getManagedHttpsPresentation,
} from '#/utils/domain-presentation';

const props = defineProps<{
  detail?: boolean;
  edge?: EdgeHttpsInfo | null;
  info?: ManagedHttpsInfo | null;
}>();

const presentation = computed(() => getEdgeHttpsPresentation(props.edge));
const legacyPresentation = computed(() =>
  getManagedHttpsPresentation(props.info),
);
const showDeploymentRenewal = computed(
  () =>
    props.edge?.renewal !== 'scheduled' &&
    props.info?.configured === true &&
    props.info.covered === true &&
    ['active', 'expired', 'expiring'].includes(props.info.status) &&
    typeof props.info.autoRenew === 'boolean',
);
</script>

<template>
  <div class="min-w-0 space-y-1">
    <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span class="text-sm text-muted-foreground">
        {{ $t('shared.domain.edgeHttps.label') }}
      </span>
      <Tag :color="presentation.color" class="m-0">
        {{ $t(`shared.domain.edgeHttps.${presentation.key}`) }}
      </Tag>
      <span class="text-xs text-muted-foreground">
        {{
          $t(
            edge?.renewal === 'scheduled'
              ? 'shared.domain.edgeHttps.renewalScheduled'
              : 'shared.domain.edgeHttps.renewalUnknown',
          )
        }}
      </span>
    </div>
    <p v-if="showDeploymentRenewal" class="text-xs text-muted-foreground">
      {{
        $t(
          info?.autoRenew
            ? 'shared.domain.managedHttps.autoRenew'
            : 'shared.domain.managedHttps.manualRenew',
        )
      }}
    </p>
    <dl
      v-if="
        edge &&
        (edge.issuer ||
          edge.issuedAt ||
          edge.expiresAt ||
          edge.checkedAt ||
          (detail && (edge.fingerprintSha256 || edge.dnsNames?.length)))
      "
      class="gap-x-3 gap-y-1 text-xs"
      :class="detail ? 'grid sm:grid-cols-2' : 'flex flex-wrap'"
    >
      <div v-if="edge.issuer" class="flex flex-wrap gap-x-1">
        <dt class="text-muted-foreground">
          {{ $t('shared.domain.edgeHttps.issuer') }}
        </dt>
        <dd class="m-0 break-words">{{ edge.issuer }}</dd>
      </div>
      <div v-if="edge.issuedAt" class="flex flex-wrap gap-x-1">
        <dt class="text-muted-foreground">
          {{ $t('shared.domain.edgeHttps.issuedAt') }}
        </dt>
        <dd class="m-0">{{ formatDate(edge.issuedAt) }}</dd>
      </div>
      <div v-if="edge.expiresAt" class="flex flex-wrap gap-x-1">
        <dt class="text-muted-foreground">
          {{ $t('shared.domain.edgeHttps.expiresAt') }}
        </dt>
        <dd class="m-0">{{ formatDate(edge.expiresAt) }}</dd>
      </div>
      <div v-if="edge.checkedAt" class="flex flex-wrap gap-x-1">
        <dt class="text-muted-foreground">
          {{ $t('shared.domain.edgeHttps.checkedAt') }}
        </dt>
        <dd class="m-0">{{ formatDate(edge.checkedAt) }}</dd>
      </div>
      <div v-if="detail && edge.dnsNames?.length" class="sm:col-span-2">
        <dt class="text-muted-foreground">
          {{ $t('shared.domain.certificateMaterial.dnsNames') }}
        </dt>
        <dd class="m-0 break-all font-mono">{{ edge.dnsNames.join(', ') }}</dd>
      </div>
      <div v-if="detail && edge.fingerprintSha256" class="sm:col-span-2">
        <dt class="text-muted-foreground">
          {{ $t('shared.domain.edgeHttps.fingerprint') }}
        </dt>
        <dd class="m-0 break-all font-mono">{{ edge.fingerprintSha256 }}</dd>
      </div>
    </dl>
    <p
      v-else-if="!edge && info?.configured"
      class="flex flex-wrap gap-x-2 text-xs text-muted-foreground"
    >
      <span>{{ $t('shared.domain.edgeHttps.legacyPem') }}</span>
      <span>
        {{ $t(`shared.domain.managedHttps.${legacyPresentation.key}`) }}
      </span>
      <span v-if="detail && info.covered && info.expiresAt">
        {{ $t('shared.domain.edgeHttps.expiresAt') }}
        {{ formatDate(info.expiresAt) }}
      </span>
    </p>
    <p v-if="detail" class="text-xs text-muted-foreground">
      {{ $t('shared.domain.edgeHttps.managedNote') }}
    </p>
  </div>
</template>
