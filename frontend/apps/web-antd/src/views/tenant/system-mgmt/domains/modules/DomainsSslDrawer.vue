<script lang="ts" setup>
/**
 * 企业端 SSL 证书管理抽屉
 * Tenant SSL cert management drawer
 *
 * 功能：查看证书状态与详情；平台证书签发/续期/自动续期；自定义证书上传/删除。
 * View status/detail; platform cert provision/renew/auto-renew; custom cert upload/delete.
 */

import type { TenantDomainSslDrawerData } from '#/types/domain';

import { computed, onScopeDispose, ref } from 'vue';

import { useVbenDrawer } from '@vben/common-ui';
import { IconifyIcon } from '@vben/icons';

import {
  Alert,
  Button,
  Descriptions,
  Divider,
  message,
  Modal,
  Spin,
  Switch,
  Tag,
  Textarea,
} from 'ant-design-vue';

import {
  deleteTenantSslCertApi,
  exportTenantSslPrivateKeyApi,
  getTenantSslDetailApi,
  getTenantSslPublicCertificateApi,
  provisionTenantSslApi,
  renewTenantSslApi,
  updateTenantSslAutoRenewApi,
  uploadTenantSslCertApi,
} from '#/api/tenant/domain';
import DomainCertificateMaterial from '#/components/business/domain-certificate-material.vue';
import DomainManagedHttps from '#/components/business/domain-managed-https.vue';
import { useDomainSslDetail } from '#/composables/use-domain-ssl-detail';
import { $t } from '#/locales';
import { useAccess } from '#/utils';
import { formatDate } from '#/utils/common';
import {
  canCopyManagedPublicCertificate,
  getDomainSslPresentation,
  isCurrentCertificate,
  supportsCertificateRenewal,
  usesManagedDomainHttps,
} from '#/utils/domain-presentation';

// State / 状态
const drawerData = ref<null | TenantDomainSslDrawerData>(null);
const certificateMaterial =
  ref<InstanceType<typeof DomainCertificateMaterial>>();
const isManagedDomain = computed(
  () => !!drawerData.value && usesManagedDomainHttps(drawerData.value),
);
const actionLoading = ref(false);
const provisionRequested = ref(false);
const { sslDetail, loading, loadFailed, loadSslDetail, resetSslDetail } =
  useDomainSslDetail(() =>
    drawerData.value
      ? getTenantSslDetailApi(drawerData.value.domainId)
      : Promise.resolve(null),
  );
const showUploadForm = ref(false);
const uploadForm = ref({ certificate: '', chain: '', privateKey: '' });
let disposed = false;
let generation = 0;
type ViewOwner = TenantDomainSslDrawerData & { generation: number };
let deleteIntent: null | ViewOwner = null;
let deleteConfirmation: ReturnType<typeof Modal.confirm> | undefined;

function currentOwner(): null | ViewOwner {
  return drawerData.value && !disposed
    ? { ...drawerData.value, generation }
    : null;
}

function ownsView(owner: ViewOwner) {
  return (
    !disposed &&
    generation === owner.generation &&
    drawerData.value?.domainId === owner.domainId
  );
}

function beginAction(allowed: boolean) {
  const owner = currentOwner();
  if (!owner || !allowed || actionLoading.value) return null;
  actionLoading.value = true;
  certificateMaterial.value?.clear();
  return owner;
}

function resetView() {
  generation++;
  certificateMaterial.value?.clear();
  drawerData.value = null;
  resetSslDetail();
  actionLoading.value = false;
  provisionRequested.value = false;
  showUploadForm.value = false;
  uploadForm.value = { certificate: '', chain: '', privateKey: '' };
  deleteIntent = null;
  const confirmation = deleteConfirmation;
  deleteConfirmation = undefined;
  confirmation?.destroy();
}

onScopeDispose(() => {
  disposed = true;
  resetView();
});

// Computed properties / 计算属性
const title = computed(() =>
  drawerData.value
    ? `${$t('tenant.system.domain.ssl.title')} - ${drawerData.value.domain}`
    : $t('tenant.system.domain.ssl.title'),
);
const { hasAccessByCodes } = useAccess();
const canProvisionSsl = hasAccessByCodes(['tenant_domain:ssl_provision']);
const canRenewSsl = hasAccessByCodes(['tenant_domain:ssl_renew']);
const canUploadSsl = hasAccessByCodes(['tenant_domain:ssl_upload']);
const canDeleteSsl = hasAccessByCodes(['tenant_domain:ssl_delete']);
const canToggleSslAutoRenew = hasAccessByCodes([
  'tenant_domain:ssl_auto_renew',
]);
const canViewSslDetail = computed(() =>
  hasAccessByCodes(['tenant_domain:ssl_detail']),
);
const isProvisioning = computed(
  () =>
    !isCurrentCertificate(sslDetail.value) &&
    (drawerData.value?.sslStatus === 'provisioning' ||
      provisionRequested.value),
);
const canRequestInitialSsl = computed(
  () =>
    !isManagedDomain.value &&
    canViewSslDetail.value &&
    canProvisionSsl &&
    !isProvisioning.value &&
    !loading.value &&
    !loadFailed.value &&
    !isCurrentCertificate(sslDetail.value),
);
const canCopyPublicCertificate = computed(() => {
  const domain = drawerData.value;
  if (!domain?.isVerified || !canViewSslDetail.value) return false;
  if (isManagedDomain.value) return canCopyManagedPublicCertificate(domain);
  return (
    isCurrentCertificate(sslDetail.value) && !!sslDetail.value?.hasCertificate
  );
});
const exportableCertificateId = computed(() =>
  canViewSslDetail.value &&
  hasAccessByCodes(['tenant_domain:ssl_export_private_key']) &&
  drawerData.value?.isVerified &&
  !isManagedDomain.value &&
  sslDetail.value?.canExportPrivateKey
    ? sslDetail.value.id
    : undefined,
);
const canRenewCurrentSsl = computed(
  () =>
    !isManagedDomain.value &&
    canRenewSsl &&
    supportsCertificateRenewal(sslDetail.value),
);
const canToggleCurrentSslAutoRenew = computed(
  () =>
    !isManagedDomain.value &&
    canToggleSslAutoRenew &&
    supportsCertificateRenewal(sslDetail.value),
);

// Drawer / 抽屉
async function showView(data?: TenantDomainSslDrawerData) {
  resetView();
  if (!data) return;
  drawerData.value = data;
  if (!isManagedDomain.value && canViewSslDetail.value) await loadSslDetail();
}

const [Drawer, drawerApi] = useVbenDrawer({
  async onOpenChange(isOpen) {
    if (disposed) return;
    await showView(
      isOpen ? drawerApi.getData<TenantDomainSslDrawerData>() : undefined,
    );
  },
  footer: false,
});

/** 签发平台证书 / Provision platform cert */
async function onProvision() {
  const owner = beginAction(canRequestInitialSsl.value);
  if (!owner) return;
  try {
    await provisionTenantSslApi(owner.domainId, {
      requireAutoRenew: true,
    });
    if (!ownsView(owner)) return;
    provisionRequested.value = true;
    message.success($t('shared.domain.certificateRenewal.provisionRequested'));
    await loadSslDetail();
  } catch {
  } finally {
    if (ownsView(owner)) actionLoading.value = false;
  }
}

async function loadPublicCertificate() {
  const owner = currentOwner();
  if (!owner || !canCopyPublicCertificate.value || actionLoading.value)
    throw new Error('public_certificate_unavailable');
  return getTenantSslPublicCertificateApi(owner.domainId, {
    showCodeMessage: false,
    showErrorMessage: false,
  });
}

async function requestPrivateKey(
  certificateId: number,
  password: string,
  signal: AbortSignal,
) {
  const owner = currentOwner();
  if (
    !owner ||
    exportableCertificateId.value !== certificateId ||
    actionLoading.value
  )
    throw new Error('private_key_unavailable');
  return exportTenantSslPrivateKeyApi(
    owner.domainId,
    { certificate_id: certificateId, password },
    signal,
  );
}

/** 续期平台证书 / Renew platform cert */
async function onRenew() {
  const owner = beginAction(canRenewCurrentSsl.value);
  if (!owner) return;
  try {
    await renewTenantSslApi(owner.domainId);
    if (!ownsView(owner)) return;
    message.success($t('tenant.system.domain.ssl.renewStarted'));
    await loadSslDetail();
  } catch {
  } finally {
    if (ownsView(owner)) actionLoading.value = false;
  }
}

/** 切换自动续期 / Toggle auto-renew */
async function onToggleAutoRenew(checked: boolean) {
  const owner = beginAction(canToggleCurrentSslAutoRenew.value);
  if (!owner) return;
  try {
    const result = await updateTenantSslAutoRenewApi(owner.domainId, checked);
    if (!ownsView(owner)) return;
    sslDetail.value = result;
    message.success($t('tenant.system.domain.ssl.autoRenewUpdated'));
  } catch {
  } finally {
    if (ownsView(owner)) actionLoading.value = false;
  }
}

/** 上传自定义证书 / Upload custom cert */
async function onUpload() {
  if (disposed || actionLoading.value || isManagedDomain.value || !canUploadSsl)
    return;
  if (!uploadForm.value.certificate || !uploadForm.value.privateKey) {
    message.warning($t('tenant.system.domain.ssl.uploadRequired'));
    return;
  }
  const owner = beginAction(true);
  if (!owner) return;
  try {
    await uploadTenantSslCertApi(owner.domainId, {
      certificate: uploadForm.value.certificate,
      certificate_chain: uploadForm.value.chain || undefined,
      private_key: uploadForm.value.privateKey,
    });
    if (!ownsView(owner)) return;
    message.success($t('tenant.system.domain.ssl.uploadSuccess'));
    showUploadForm.value = false;
    uploadForm.value = { certificate: '', chain: '', privateKey: '' };
    await loadSslDetail();
  } catch {
  } finally {
    if (ownsView(owner)) actionLoading.value = false;
  }
}

/** 删除证书 / Delete cert */
async function onDelete() {
  const owner = currentOwner();
  if (
    !owner ||
    isManagedDomain.value ||
    !canDeleteSsl ||
    actionLoading.value ||
    deleteIntent
  )
    return;
  deleteIntent = owner;
  deleteConfirmation = Modal.confirm({
    title: $t('tenant.system.domain.ssl.deleteTitle'),
    content: $t('tenant.system.domain.ssl.deleteConfirm'),
    okType: 'danger',
    onCancel() {
      if (deleteIntent !== owner) return;
      deleteIntent = null;
      deleteConfirmation = undefined;
    },
    async onOk() {
      if (
        deleteIntent !== owner ||
        !ownsView(owner) ||
        !canDeleteSsl ||
        actionLoading.value
      )
        return;
      actionLoading.value = true;
      certificateMaterial.value?.clear();
      try {
        await deleteTenantSslCertApi(owner.domainId);
        if (!ownsView(owner)) return;
        message.success($t('tenant.system.domain.ssl.deleteSuccess'));
        sslDetail.value = null;
        await loadSslDetail();
      } catch {
      } finally {
        if (ownsView(owner)) actionLoading.value = false;
        if (deleteIntent === owner) {
          deleteIntent = null;
          deleteConfirmation = undefined;
        }
      }
    },
  });
}

/** 获取 SSL 状态标签配置 / Get SSL status tag config */
function getSslStatusConfig(status?: string) {
  const presentation = getDomainSslPresentation(status);
  return {
    ...presentation,
    text: $t(`tenant.system.domain.ssl.${presentation.key}`),
  };
}

/** 打开抽屉 / Open drawer */
function open(data: TenantDomainSslDrawerData) {
  if (disposed) return;
  drawerApi.setData(data);
  if (drawerData.value) void showView(data);
  else drawerApi.open();
}

defineExpose({ open });
</script>

<template>
  <Drawer :title="title" class="w-full sm:w-[840px] sm:max-w-full">
    <Alert
      v-if="!isManagedDomain"
      type="info"
      class="mb-4"
      :message="$t('shared.domain.publicationUnconfirmed')"
      show-icon
    >
      <template #description>
        <p>{{ $t('shared.domain.certificateDeploymentHint') }}</p>
        <ol class="mt-2 list-decimal space-y-1 pl-4">
          <li>{{ $t('shared.domain.publicationInstallStep') }}</li>
          <li>{{ $t('shared.domain.publicationVerifyStep') }}</li>
        </ol>
      </template>
    </Alert>
    <Spin :spinning="loading">
      <DomainManagedHttps
        v-if="isManagedDomain"
        :info="drawerData?.managedHttps"
        :edge="drawerData?.edgeHttps"
        detail
      />
      <Alert
        v-else-if="loadFailed"
        type="error"
        :message="$t('common.loadFailed')"
        show-icon
      >
        <template #action>
          <Button :loading="loading" @click="loadSslDetail">
            {{ $t('shared.domain.retry') }}
          </Button>
        </template>
      </Alert>
      <template v-else-if="!loading && sslDetail">
        <!-- 证书详情 -->
        <div class="mb-4">
          <h4 class="mb-3 text-sm font-medium">
            {{ $t('tenant.system.domain.sslStatus') }}
          </h4>
          <Descriptions :column="{ xs: 1, sm: 1, md: 2 }" bordered size="small">
            <Descriptions.Item :label="$t('common.status')">
              <Tag :color="getSslStatusConfig(sslDetail.status).color">
                {{ getSslStatusConfig(sslDetail.status).text }}
              </Tag>
            </Descriptions.Item>
            <Descriptions.Item
              :label="$t('tenant.system.domain.ssl.typeLabel')"
            >
              {{
                sslDetail.certType === 'platform'
                  ? $t('tenant.system.domain.ssl.typePlatform')
                  : $t('tenant.system.domain.ssl.typeCustom')
              }}
            </Descriptions.Item>
            <Descriptions.Item
              v-if="sslDetail.issuer"
              :label="$t('tenant.system.domain.ssl.issuer')"
            >
              {{ sslDetail.issuer }}
            </Descriptions.Item>
            <Descriptions.Item
              v-if="sslDetail.issuedAt"
              :label="$t('tenant.system.domain.ssl.issuedAt')"
            >
              {{ formatDate(sslDetail.issuedAt) }}
            </Descriptions.Item>
            <Descriptions.Item
              v-if="sslDetail.expiresAt"
              :label="$t('tenant.system.domain.ssl.expiresAt')"
            >
              {{ formatDate(sslDetail.expiresAt) }}
            </Descriptions.Item>
            <Descriptions.Item
              v-if="isCurrentCertificate(sslDetail)"
              :label="$t('shared.domain.certificateRenewal.label')"
            >
              <div class="flex flex-wrap items-center gap-2">
                <Switch
                  v-if="canToggleCurrentSslAutoRenew"
                  :aria-label="$t('shared.domain.certificateRenewal.label')"
                  :checked="sslDetail.autoRenew"
                  :loading="actionLoading"
                  size="small"
                  @change="
                    (val: boolean | string | number) => onToggleAutoRenew(!!val)
                  "
                />
                <span class="text-xs text-muted-foreground">
                  {{
                    $t(
                      sslDetail.certType === 'custom'
                        ? 'shared.domain.certificateRenewal.manual'
                        : sslDetail.autoRenew
                          ? 'shared.domain.certificateRenewal.enabled'
                          : 'shared.domain.certificateRenewal.disabled',
                    )
                  }}
                </span>
              </div>
            </Descriptions.Item>
            <Descriptions.Item
              v-if="sslDetail.dnsNames?.length"
              :label="$t('shared.domain.certificateMaterial.dnsNames')"
            >
              <span class="break-all font-mono">{{
                sslDetail.dnsNames.join(', ')
              }}</span>
            </Descriptions.Item>
            <Descriptions.Item
              v-if="sslDetail.renewalError"
              :label="$t('tenant.system.domain.ssl.renewalError')"
            >
              <span class="text-xs text-destructive">{{
                sslDetail.renewalError
              }}</span>
            </Descriptions.Item>
          </Descriptions>
        </div>

        <!-- 操作按钮 -->
        <div class="mb-4 flex flex-wrap gap-2">
          <Button
            v-if="canRenewCurrentSsl"
            type="primary"
            size="small"
            :loading="actionLoading"
            @click="onRenew"
          >
            <IconifyIcon icon="lucide:refresh-cw" class="mr-1 size-3" />
            {{ $t('tenant.system.domain.ssl.renew') }}
          </Button>
          <Button
            v-if="canRequestInitialSsl"
            type="primary"
            size="small"
            :loading="actionLoading"
            @click="onProvision"
          >
            <IconifyIcon icon="lucide:shield-check" class="mr-1 size-3" />
            {{ $t('shared.domain.certificateRenewal.provision') }}
          </Button>
          <Button
            v-if="canUploadSsl"
            size="small"
            @click="showUploadForm = !showUploadForm"
          >
            <IconifyIcon icon="lucide:upload" class="mr-1 size-3" />
            {{ $t('tenant.system.domain.ssl.upload') }}
          </Button>
          <Button
            v-if="canDeleteSsl"
            danger
            size="small"
            :loading="actionLoading"
            @click="onDelete"
          >
            <IconifyIcon icon="lucide:trash-2" class="mr-1 size-3" />
            {{ $t('tenant.system.domain.ssl.deleteCert') }}
          </Button>
        </div>
      </template>

      <!-- 无证书状态 -->
      <template v-else-if="!loading">
        <div
          class="flex flex-col items-center justify-center py-12 text-muted-foreground"
        >
          <IconifyIcon icon="lucide:shield-off" class="mb-3 size-12" />
          <p class="mb-4 text-sm">
            {{
              $t(
                isProvisioning
                  ? 'shared.domain.certificateRenewal.provisioning'
                  : 'tenant.system.domain.ssl.none',
              )
            }}
          </p>
          <div class="flex gap-2">
            <Button
              v-if="canRequestInitialSsl"
              type="primary"
              size="small"
              :loading="actionLoading"
              @click="onProvision"
            >
              <IconifyIcon icon="lucide:shield-check" class="mr-1 size-3" />
              {{ $t('shared.domain.certificateRenewal.provision') }}
            </Button>
            <Button
              v-if="canUploadSsl"
              size="small"
              @click="showUploadForm = !showUploadForm"
            >
              <IconifyIcon icon="lucide:upload" class="mr-1 size-3" />
              {{ $t('tenant.system.domain.ssl.upload') }}
            </Button>
          </div>
        </div>
      </template>

      <DomainCertificateMaterial
        v-if="drawerData && (isManagedDomain || (!loading && !loadFailed))"
        :key="`certificate-material-${generation}`"
        ref="certificateMaterial"
        class="mt-4"
        :certificate-id="exportableCertificateId"
        :disabled="actionLoading"
        :host-managed="isManagedDomain"
        :load-public-certificate="loadPublicCertificate"
        :public-certificate-available="canCopyPublicCertificate"
        :request-private-key="requestPrivateKey"
      />

      <!-- 上传自定义证书表单 -->
      <template
        v-if="
          !isManagedDomain &&
          showUploadForm &&
          canUploadSsl &&
          !loadFailed &&
          !loading
        "
      >
        <Divider />
        <div>
          <h4 class="mb-3 text-sm font-medium">
            {{ $t('tenant.system.domain.ssl.upload') }}
          </h4>
          <div class="flex flex-col gap-3">
            <div>
              <label class="mb-1 block text-xs font-medium">
                {{ $t('tenant.system.domain.ssl.certLabel') }}
              </label>
              <Textarea
                v-model:value="uploadForm.certificate"
                :rows="4"
                placeholder="-----BEGIN CERTIFICATE-----&#10;...&#10;-----END CERTIFICATE-----"
              />
            </div>
            <div>
              <label class="mb-1 block text-xs font-medium">
                {{ $t('tenant.system.domain.ssl.keyLabel') }}
              </label>
              <Textarea
                v-model:value="uploadForm.privateKey"
                :rows="4"
                placeholder="-----BEGIN PRIVATE KEY-----&#10;...&#10;-----END PRIVATE KEY-----"
              />
            </div>
            <div>
              <label class="mb-1 block text-xs font-medium">
                {{ $t('tenant.system.domain.ssl.chainLabel') }}
                <span class="text-muted-foreground"
                  >({{ $t('common.optional') }})</span
                >
              </label>
              <Textarea
                v-model:value="uploadForm.chain"
                :rows="3"
                placeholder="-----BEGIN CERTIFICATE-----&#10;...&#10;-----END CERTIFICATE-----"
              />
            </div>
            <div class="flex gap-2">
              <Button
                type="primary"
                size="small"
                :loading="actionLoading"
                @click="onUpload"
              >
                {{ $t('common.confirm') }}
              </Button>
              <Button size="small" @click="showUploadForm = false">
                {{ $t('common.cancel') }}
              </Button>
            </div>
          </div>
        </div>
      </template>
    </Spin>
  </Drawer>
</template>
