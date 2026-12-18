<script lang="ts" setup>
/**
 * 操作日志详情抽屉
 */
import type { adminApi } from '#/api';
import type { IdentityDetailMeta } from '#/views/_shared/identity/identity-interactions';

import { computed } from 'vue';

import { IconifyIcon } from '@vben/icons';

import {
  Descriptions,
  DescriptionsItem,
  Divider,
  Spin,
  Tag,
} from 'ant-design-vue';

import { getOperationLogDetailApi } from '#/api/admin/operation-log';
import { IdentitySummaryCard } from '#/components/business/identity-display';
import { $t } from '#/locales';
import { formatDate } from '#/utils/common';
import IdentityTrigger from '#/views/_shared/identity/IdentityTrigger.vue';
import { useOperationLogDetail } from '#/views/_shared/operation-log/use-operation-log-detail';

import {
  createOperationLogIdentityModel,
  getMethodColor,
  getStatusColor,
} from '../data';

defineOptions({ name: 'LogDetail' });

type OperationLogInfo = adminApi.OperationLogInfo;

const { Drawer, detail, loading } = useOperationLogDetail<OperationLogInfo>(
  getOperationLogDetailApi,
);

/**
 * 响应状态颜色映射
 */
const statusCodeType = computed(() => {
  if (!detail.value) return 'default';
  return getStatusColor(detail.value.statusCode);
});

const identityDetailContext = computed(() =>
  $t('admin.system.operationLog.detail'),
);

function buildDetailMeta(value: OperationLogInfo): IdentityDetailMeta {
  return {
    username: value.username,
    orgNodeName: value.orgNodeName,
    roleName: value.roleName,
    userType: value.userType,
    createdAt: value.createdAt,
  };
}
</script>

<template>
  <Drawer
    :title="$t('admin.system.operationLog.detail')"
    class="w-[600px]"
    :footer="false"
  >
    <Spin :spinning="loading">
      <template v-if="detail">
        <!-- 用户信息 -->
        <div class="mb-4">
          <div class="mb-2 flex items-center gap-2 text-base font-medium">
            <IconifyIcon icon="lucide:user" class="text-primary" />
            {{ $t('admin.system.operationLog.userInfo') }}
          </div>
          <IdentityTrigger
            :model="
              createOperationLogIdentityModel({
                avatar: detail.avatar,
                displayName: detail.displayName,
                id: detail.userId ?? detail.id,
                isActive: detail.isActive,
                isLeader: detail.isLeader,
                isOwner: detail.isOwner,
                nickname: detail.nickname,
                orgNodeName: detail.orgNodeName,
                roleName: detail.roleName,
                userType: detail.userType,
                username: detail.username,
              })
            "
            :meta="buildDetailMeta(detail)"
            :context="identityDetailContext"
          >
            <template #default="{ detailRequest }">
              <IdentitySummaryCard
                :detail-request="detailRequest"
                :model="
                  createOperationLogIdentityModel({
                    avatar: detail.avatar,
                    displayName: detail.displayName,
                    id: detail.userId ?? detail.id,
                    isActive: detail.isActive,
                    isLeader: detail.isLeader,
                    isOwner: detail.isOwner,
                    nickname: detail.nickname,
                    orgNodeName: detail.orgNodeName,
                    roleName: detail.roleName,
                    userType: detail.userType,
                    username: detail.username,
                  })
                "
                mode="embedded"
              />
            </template>
          </IdentityTrigger>
        </div>

        <Divider class="!my-4" />

        <!-- 请求信息 -->
        <div class="mb-4">
          <div class="mb-2 flex items-center gap-2 text-base font-medium">
            <IconifyIcon icon="lucide:send" class="text-primary" />
            {{ $t('admin.system.operationLog.requestInfo') }}
          </div>
          <Descriptions :column="2" bordered size="small">
            <DescriptionsItem :label="$t('admin.system.operationLog.module')">
              <Tag
                color="blue"
                class="!whitespace-normal break-all"
                :title="detail.moduleLabel || detail.module || '-'"
              >
                {{ detail.moduleLabel || detail.module || '-' }}
              </Tag>
            </DescriptionsItem>
            <DescriptionsItem :label="$t('admin.system.operationLog.action')">
              <Tag
                color="purple"
                class="!whitespace-normal break-all"
                :title="detail.actionLabel || detail.action || '-'"
              >
                {{ detail.actionLabel || detail.action || '-' }}
              </Tag>
            </DescriptionsItem>
            <DescriptionsItem :label="$t('admin.system.operationLog.method')">
              <Tag :color="getMethodColor(detail.method)">
                {{ detail.method }}
              </Tag>
            </DescriptionsItem>
            <DescriptionsItem
              :label="$t('admin.system.operationLog.createdAt')"
            >
              {{ formatDate(detail.createdAt) }}
            </DescriptionsItem>
            <DescriptionsItem
              :label="$t('admin.system.operationLog.traceId')"
              :span="2"
            >
              <code class="break-all rounded bg-accent px-1 py-0.5 text-xs">
                {{ detail.traceId || '-' }}
              </code>
            </DescriptionsItem>
            <DescriptionsItem
              :label="$t('admin.system.operationLog.path')"
              :span="2"
            >
              <code class="break-all rounded bg-accent px-1 py-0.5 text-xs">
                {{ detail.path }}
              </code>
            </DescriptionsItem>
            <DescriptionsItem
              :label="$t('admin.system.operationLog.queryParams')"
              :span="2"
            >
              <template v-if="detail.queryParams">
                <pre
                  class="m-0 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded bg-accent p-2 text-xs"
                  >{{ JSON.stringify(detail.queryParams, null, 2) }}</pre
                >
              </template>
              <span v-else class="text-muted-foreground">-</span>
            </DescriptionsItem>
            <DescriptionsItem
              :label="$t('admin.system.operationLog.requestBody')"
              :span="2"
            >
              <template v-if="detail.requestBody">
                <pre
                  class="m-0 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded bg-accent p-2 text-xs"
                  >{{ JSON.stringify(detail.requestBody, null, 2) }}</pre
                >
              </template>
              <span v-else class="text-muted-foreground">-</span>
            </DescriptionsItem>
          </Descriptions>
        </div>

        <Divider class="!my-4" />

        <!-- 响应信息 -->
        <div class="mb-4">
          <div class="mb-2 flex items-center gap-2 text-base font-medium">
            <IconifyIcon icon="lucide:reply" class="text-primary" />
            {{ $t('admin.system.operationLog.responseInfo') }}
          </div>
          <Descriptions :column="2" bordered size="small">
            <DescriptionsItem
              :label="$t('admin.system.operationLog.statusCode')"
            >
              <Tag :color="statusCodeType">{{ detail.statusCode }}</Tag>
            </DescriptionsItem>
            <DescriptionsItem
              :label="$t('admin.system.operationLog.responseCode')"
            >
              <Tag :color="detail.responseCode === 0 ? 'success' : 'error'">
                {{ detail.responseCode }}
              </Tag>
            </DescriptionsItem>
            <DescriptionsItem
              :label="$t('admin.system.operationLog.responseMessage')"
              :span="2"
            >
              <span class="break-all text-xs text-muted-foreground">
                {{ detail.responseMessage || '-' }}
              </span>
            </DescriptionsItem>
            <DescriptionsItem
              :label="$t('admin.system.operationLog.durationMs')"
              :span="2"
            >
              <span
                :class="
                  detail.durationMs > 1000 ? 'text-warning' : 'text-foreground'
                "
              >
                {{ detail.durationMs }} ms
              </span>
            </DescriptionsItem>
          </Descriptions>
        </div>

        <Divider class="!my-4" />

        <!-- 客户端信息 -->
        <div>
          <div class="mb-2 flex items-center gap-2 text-base font-medium">
            <IconifyIcon icon="lucide:monitor" class="text-primary" />
            {{ $t('admin.system.operationLog.clientInfo') }}
          </div>
          <Descriptions :column="1" bordered size="small">
            <DescriptionsItem :label="$t('admin.system.operationLog.ip')">
              <code class="rounded bg-accent px-1 py-0.5 text-xs">
                {{ detail.ip }}
              </code>
            </DescriptionsItem>
            <DescriptionsItem
              :label="$t('admin.system.operationLog.userAgent')"
            >
              <span class="break-all text-xs text-muted-foreground">
                {{ detail.userAgent || '-' }}
              </span>
            </DescriptionsItem>
          </Descriptions>
        </div>
      </template>
    </Spin>
  </Drawer>
</template>
