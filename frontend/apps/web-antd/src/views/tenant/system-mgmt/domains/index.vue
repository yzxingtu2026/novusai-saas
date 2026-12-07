<script lang="ts" setup>
import type { DnsGuideData, TenantDomainInfo } from './modules/domains-types';

import { computed, onMounted, onScopeDispose, ref } from 'vue';

import { Page } from '@vben/common-ui';
import { IconifyIcon } from '@vben/icons';

import {
  Badge,
  Button,
  Card,
  Empty,
  message,
  Popconfirm,
  Space,
  Spin,
  Tag,
  Tooltip,
} from 'ant-design-vue';

import {
  deleteTenantDomainApi,
  getTenantDomainsApi,
  setPrimaryDomainApi,
  verifyTenantDomainApi,
} from '#/api/tenant/domain';
import DomainEdgeHttps from '#/components/business/domain-edge-https.vue';
import DomainManagedHttps from '#/components/business/domain-managed-https.vue';
import { $t } from '#/locales';
import { useAccess } from '#/utils';
import { copyToClipboard, formatDate } from '#/utils/common';

import {
  getDomainTypeConfig,
  getSslStatusConfig,
  getVerificationStatusConfig,
} from './data';
import DomainsAddDrawer from './modules/DomainsAddDrawer.vue';
import DomainsDetailDrawer from './modules/DomainsDetailDrawer.vue';
import DomainsDnsGuideModal from './modules/DomainsDnsGuideModal.vue';
import DomainsSslDrawer from './modules/DomainsSslDrawer.vue';

defineOptions({ name: 'TenantDomains' });

const t = (key: string) => $t(`tenant.system.domain.${key}`);
const { hasAccessByCodes } = useAccess();
const canCreateDomain = computed(() =>
  hasAccessByCodes(['tenant_domain:create']),
);
const canViewDomainDetail = hasAccessByCodes(['tenant_domain:detail']);
const canSetPrimaryDomain = hasAccessByCodes(['tenant_domain:set_primary']);
const canDeleteDomain = hasAccessByCodes(['tenant_domain:delete']);
const canViewDomainSslDetail = hasAccessByCodes(['tenant_domain:ssl_detail']);

// State / 状态
const domains = ref<TenantDomainInfo[]>([]);
const pendingRead = ref<'page' | 'refresh' | null>(null);
const loading = computed(() => pendingRead.value === 'page');
const refreshing = computed(() => pendingRead.value === 'refresh');
let latestRead = 0;
let disposed = false;

// Refs / 引用
const addDrawerRef = ref<InstanceType<typeof DomainsAddDrawer>>();
const detailDrawerRef = ref<InstanceType<typeof DomainsDetailDrawer>>();
const dnsGuideModalRef = ref<InstanceType<typeof DomainsDnsGuideModal>>();
const sslDrawerRef = ref<InstanceType<typeof DomainsSslDrawer>>();

function onOpenSsl(domain: TenantDomainInfo) {
  openSslDrawer(domain);
}

// Lifecycle / 生命周期
onMounted(() => {
  void loadDomains();
});
onScopeDispose(() => {
  disposed = true;
  latestRead++;
});

// Actions / 操作
async function loadDomains(kind: 'page' | 'refresh' = 'page') {
  if (disposed) return;
  const owner = ++latestRead;
  pendingRead.value = kind;
  try {
    const result = await getTenantDomainsApi();
    if (owner === latestRead) domains.value = result.items;
  } catch {
  } finally {
    if (owner === latestRead) pendingRead.value = null;
  }
}

function onOpenAddDrawer() {
  if (!canCreateDomain.value) return;
  openAddDrawer();
}

async function onAddSuccess(newDomain: TenantDomainInfo) {
  await loadDomains();
  if (!disposed && newDomain.verificationStatus === 'pending') {
    onOpenDnsGuide(newDomain);
  }
}

function onOpenDetail(domain: TenantDomainInfo) {
  openDetailDrawer(domain);
}

function openDetailDrawer(domain: TenantDomainInfo) {
  detailDrawerRef.value?.open({
    domainId: domain.id,
  });
}

async function onDetailSuccess() {
  await loadDomains();
}

function onOpenDnsGuide(domain: TenantDomainInfo) {
  openDnsGuideModal(domain);
}

function buildDnsGuideData(domain: TenantDomainInfo): DnsGuideData {
  return {
    domain: domain.domain,
    domainId: domain.id,
    verificationInfo: domain.verificationInfo,
    verificationToken: domain.verificationToken,
    cnameTarget: domain.cnameTarget,
  };
}

function openAddDrawer(defaults?: { domain?: string; remark?: string }) {
  addDrawerRef.value?.open(defaults);
}

function openDnsGuideModal(domain: TenantDomainInfo) {
  dnsGuideModalRef.value?.open(buildDnsGuideData(domain));
}

function openSslDrawer(domain: TenantDomainInfo) {
  if (domain.verificationStatus !== 'verified') return;
  sslDrawerRef.value?.open({
    domainId: domain.id,
    domain: domain.domain,
    isDefault: domain.domainType === 'default',
    managedHttps: domain.managedHttps,
    edgeHttps: domain.edgeHttps,
  });
}

async function onSetPrimary(domain: TenantDomainInfo) {
  if (domain.isPrimary) return;
  if (domain.verificationStatus !== 'verified') {
    message.warning(t('messages.verifyFirst'));
    return;
  }
  try {
    await setPrimaryDomainApi(domain.id);
    message.success(t('messages.setPrimarySuccess'));
    await loadDomains();
  } catch {}
}

async function onVerifyDomain(domain: TenantDomainInfo) {
  try {
    const result = await verifyTenantDomainApi(domain.id);
    if (result.verificationStatus === 'verified') {
      message.success(t('messages.verifySuccess'));
    } else if (result.verificationStatus === 'failed') {
      message.error(t('messages.verifyFailed'));
    } else {
      message.warning(t('messages.verifyPending'));
    }
    await loadDomains();
  } catch {}
}

async function onDeleteDomain(domain: TenantDomainInfo) {
  if (domain.domainType === 'default') {
    message.warning(t('messages.cannotDeleteDefault'));
    return;
  }
  if (domain.isPrimary) {
    message.warning(t('messages.cannotDeletePrimary'));
    return;
  }
  try {
    await deleteTenantDomainApi(domain.id);
    message.success(t('messages.deleteSuccess'));
    await loadDomains();
  } catch {}
}

function onCopy(text: string) {
  copyToClipboard(text);
  message.success($t('common.copied'));
}
</script>

<template>
  <Page auto-content-height>
    <template #extra>
      <Space>
        <Button
          v-access:code="['tenant_domain:create']"
          :aria-disabled="!canCreateDomain"
          type="primary"
          @click="onOpenAddDrawer"
        >
          <IconifyIcon icon="lucide:plus" class="mr-1 size-4" />
          {{ t('add') }}
        </Button>
        <Button :loading="refreshing" @click="loadDomains('refresh')">
          <IconifyIcon icon="lucide:refresh-cw" class="mr-1 size-4" />
          {{ $t('common.refresh') }}
        </Button>
      </Space>
    </template>

    <Spin :spinning="loading">
      <!-- Empty State -->
      <div
        v-if="!loading && !refreshing && domains.length === 0"
        class="flex min-h-[400px] flex-col items-center justify-center rounded-xl border border-dashed border-border bg-card p-8"
      >
        <Empty :description="t('noDomains')" />
        <Button
          v-if="canCreateDomain"
          type="primary"
          class="mt-4"
          @click="onOpenAddDrawer"
        >
          {{ t('add') }}
        </Button>
      </div>

      <!-- Domain List (Grid Layout) -->
      <div v-else class="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        <Card
          v-for="domain in domains"
          :key="domain.id"
          class="group relative flex h-full flex-col overflow-hidden border-border transition-all hover:-translate-y-1 hover:border-primary/50 hover:shadow-lg"
          :body-style="{
            padding: '24px',
            flex: 1,
            display: 'flex',
            flexDirection: 'column',
          }"
        >
          <!-- Top: Domain Name & Tags -->
          <div class="mb-5">
            <div class="flex items-start justify-between gap-3">
              <div class="min-w-0 flex-1">
                <div class="mb-3 flex items-center gap-2">
                  <span
                    class="truncate text-xl font-bold text-foreground"
                    :title="domain.domain"
                  >
                    {{ domain.domain }}
                  </span>
                  <Tooltip
                    v-if="domain.isPrimary"
                    :title="$t('common.primary')"
                  >
                    <div
                      class="flex items-center justify-center rounded-full bg-amber-100 p-1 dark:bg-amber-900/30"
                    >
                      <IconifyIcon
                        icon="lucide:star"
                        class="size-3.5 fill-amber-500 text-amber-500"
                      />
                    </div>
                  </Tooltip>
                </div>
                <!-- Tags -->
                <div class="flex flex-wrap gap-2">
                  <Tag
                    v-if="domain.isPrimary"
                    color="blue"
                    class="mr-0 border-none px-2.5 py-0.5 text-xs font-medium"
                  >
                    {{ $t('common.primary') }}
                  </Tag>
                  <Tag
                    :color="getDomainTypeConfig(domain.domainType).color"
                    class="mr-0 border-none px-2.5 py-0.5 text-xs font-medium"
                  >
                    {{ getDomainTypeConfig(domain.domainType).text }}
                  </Tag>

                  <Tag
                    :color="
                      getVerificationStatusConfig(domain.verificationStatus)
                        .color
                    "
                    class="mr-0 px-2.5 py-0.5 text-xs font-medium"
                  >
                    {{
                      getVerificationStatusConfig(domain.verificationStatus)
                        .text
                    }}
                  </Tag>
                </div>
              </div>
            </div>
          </div>

          <!-- Divider -->
          <div class="mb-5 border-t border-dashed border-border/60"></div>

          <!-- Middle: Details -->
          <div class="flex-1 space-y-4 text-sm">
            <!-- CNAME -->
            <div
              v-if="domain.cnameTarget"
              class="group/item flex items-center justify-between gap-4"
            >
              <div class="flex items-center text-muted-foreground">
                <IconifyIcon
                  icon="lucide:globe"
                  class="mr-2 size-4 opacity-70"
                />
                <span>CNAME</span>
              </div>
              <div class="flex min-w-0 items-center gap-2">
                <div
                  class="max-w-[200px] cursor-pointer truncate rounded bg-muted/50 px-2 py-0.5 font-mono text-xs text-foreground transition-colors hover:text-primary"
                  @click="onCopy(domain.cnameTarget)"
                  :title="domain.cnameTarget"
                >
                  {{ domain.cnameTarget }}
                </div>
                <IconifyIcon
                  icon="lucide:copy"
                  class="size-3.5 cursor-pointer text-muted-foreground hover:text-primary"
                  @click="onCopy(domain.cnameTarget)"
                />
              </div>
            </div>

            <!-- SSL -->
            <div class="flex items-center justify-between gap-4">
              <div class="flex items-center text-muted-foreground">
                <IconifyIcon
                  icon="lucide:shield-check"
                  class="mr-2 size-4 opacity-70"
                />
                <span>HTTPS / SSL</span>
              </div>
              <div class="flex items-center gap-2">
                <DomainEdgeHttps
                  v-if="domain.domainType === 'default' && domain.edgeHttps"
                  :info="domain.edgeHttps"
                />
                <DomainManagedHttps
                  v-else-if="domain.domainType === 'default'"
                  :info="domain.managedHttps"
                />
                <DomainEdgeHttps
                  v-if="domain.domainType !== 'default' && domain.edgeHttps"
                  :info="domain.edgeHttps"
                />
                <Badge
                  v-if="domain.domainType !== 'default'"
                  :status="getSslStatusConfig(domain.sslStatus).status"
                  :text="getSslStatusConfig(domain.sslStatus).text"
                />
                <Button
                  v-if="
                    canViewDomainSslDetail &&
                    domain.verificationStatus === 'verified'
                  "
                  type="link"
                  size="small"
                  class="!p-0"
                  @click="onOpenSsl(domain)"
                >
                  <IconifyIcon icon="lucide:settings" class="size-3" />
                  {{
                    domain.domainType === 'default'
                      ? $t('shared.domain.managedHttps.details')
                      : $t('shared.domain.managedHttps.setup')
                  }}
                </Button>
              </div>
            </div>

            <!-- Created At -->
            <div class="flex items-center justify-between gap-4">
              <div class="flex items-center text-muted-foreground">
                <IconifyIcon
                  icon="lucide:clock"
                  class="mr-2 size-4 opacity-70"
                />
                <span>{{ $t('common.createdAt') }}</span>
              </div>
              <span class="font-mono text-xs text-foreground/80">{{
                formatDate(domain.createdAt)
              }}</span>
            </div>

            <!-- Remark -->
            <div
              v-if="domain.remark"
              class="mt-4 rounded-lg bg-muted/30 p-3 text-xs"
            >
              <div class="flex gap-2">
                <IconifyIcon
                  icon="lucide:quote"
                  class="mt-0.5 size-3 shrink-0 text-muted-foreground/50"
                />
                <p class="line-clamp-2 leading-relaxed text-muted-foreground">
                  {{ domain.remark }}
                </p>
              </div>
            </div>
          </div>

          <!-- Bottom: Actions -->
          <div class="mt-6 flex items-center justify-end gap-3 pt-4">
            <!-- DNS Guide -->
            <Button
              v-if="domain.verificationStatus !== 'verified'"
              size="small"
              class="rounded-md"
              @click="onOpenDnsGuide(domain)"
            >
              {{ t('dnsGuide') }}
            </Button>

            <!-- Verify -->
            <template v-if="domain.verificationStatus === 'pending'">
              <Button
                v-access:code="['tenant_domain:verify']"
                size="small"
                type="primary"
                ghost
                class="rounded-md"
                @click="onVerifyDomain(domain)"
              >
                {{ t('verify') }}
              </Button>
            </template>

            <!-- Set Primary -->
            <template v-else>
              <Tooltip
                v-if="!domain.isPrimary && canSetPrimaryDomain"
                :title="
                  domain.verificationStatus !== 'verified'
                    ? t('messages.verifyFirst')
                    : ''
                "
              >
                <Button
                  size="small"
                  class="rounded-md"
                  :disabled="domain.verificationStatus !== 'verified'"
                  @click="onSetPrimary(domain)"
                >
                  <IconifyIcon icon="lucide:star" class="mr-1 size-4" />
                  {{ t('setPrimary') }}
                </Button>
              </Tooltip>
            </template>

            <!-- Edit -->
            <Button
              v-if="canViewDomainDetail"
              size="small"
              class="rounded-md"
              @click="onOpenDetail(domain)"
            >
              {{ t('edit') }}
            </Button>

            <!-- Delete -->
            <Popconfirm
              v-if="
                canDeleteDomain &&
                domain.domainType === 'custom' &&
                !domain.isPrimary
              "
              :title="
                $t('tenant.system.domain.messages.confirmDelete', {
                  domain: domain.domain,
                })
              "
              @confirm="onDeleteDomain(domain)"
            >
              <Button size="small" danger type="text" class="!px-2">
                <IconifyIcon icon="lucide:trash-2" class="size-4" />
              </Button>
            </Popconfirm>
          </div>
        </Card>
      </div>
    </Spin>

    <DomainsAddDrawer ref="addDrawerRef" @success="onAddSuccess" />
    <DomainsDetailDrawer ref="detailDrawerRef" @success="onDetailSuccess" />
    <DomainsDnsGuideModal ref="dnsGuideModalRef" @success="loadDomains()" />
    <DomainsSslDrawer ref="sslDrawerRef" />
  </Page>
</template>
