<script setup lang="ts">
import type { EdgeHttpsInfo } from '#/types/domain';

import { Tag } from 'ant-design-vue';

import { $t } from '#/locales';
import { formatDate } from '#/utils/common';

defineProps<{ detail?: boolean; info: EdgeHttpsInfo }>();

const colors = {
  active: 'success',
  expiring: 'warning',
  expired: 'error',
  unknown: 'default',
} as const;
</script>

<template>
  <div
    :class="detail ? 'space-y-2 text-sm' : 'flex items-center gap-1 text-sm'"
  >
    <div>
      {{ $t('shared.domain.edgeHttps.label') }}:
      <Tag :color="colors[info.status]">
        {{ $t(`shared.domain.edgeHttps.${info.status}`) }}
      </Tag>
    </div>
    <div v-if="detail && info.issuer">
      {{ $t('shared.domain.edgeHttps.issuer') }}: {{ info.issuer }}
    </div>
    <div v-if="detail && info.issuedAt">
      {{ $t('shared.domain.edgeHttps.issuedAt') }}:
      {{ formatDate(info.issuedAt) }}
    </div>
    <div v-if="detail && info.expiresAt">
      {{ $t('shared.domain.edgeHttps.expiresAt') }}:
      {{ formatDate(info.expiresAt) }}
    </div>
    <div v-if="detail && info.fingerprintSha256">
      {{ $t('shared.domain.edgeHttps.fingerprint') }}:
      {{ info.fingerprintSha256 }}
    </div>
    <div v-if="detail && info.checkedAt">
      {{ $t('shared.domain.edgeHttps.checkedAt') }}:
      {{ formatDate(info.checkedAt) }}
    </div>
    <div v-if="detail">
      {{ $t('shared.domain.edgeHttps.renewal') }}:
      {{ $t(`shared.domain.edgeHttps.${info.renewal}`) }}
    </div>
  </div>
</template>
