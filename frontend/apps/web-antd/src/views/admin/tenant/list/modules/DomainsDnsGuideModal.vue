<script lang="ts" setup>
/**
 * DNS config guide modal
 * DNS 配置引导弹窗
 * Step-by-step guide for configuring DNS records, then initiate verification
 * 分步引导用户配置 DNS 记录，最后发起验证
 */
import type { DnsGuideData } from './domains-types';

import { onScopeDispose, ref } from 'vue';

import { useVbenModal } from '@vben/common-ui';
import { IconifyIcon } from '@vben/icons';

import {
  Alert,
  Button,
  Descriptions,
  message,
  Spin,
  Steps,
  Tag,
} from 'ant-design-vue';

import { adminApi as admin } from '#/api';
import { $t } from '#/locales';
import { copyToClipboard } from '#/utils/common';

// Emits / 组件事件
const emits = defineEmits<{
  success: [];
}>();

// 开发环境检测 / Dev mode detection (Vite built-in)
const isDev = import.meta.env.DEV;

// State / 状态
const guideData = ref<DnsGuideData | null>(null);
const currentStep = ref(0);
const verifying = ref(false);
let disposed = false;
let generation = 0;

function resetView() {
  generation++;
  guideData.value = null;
  currentStep.value = 0;
  verifying.value = false;
}

onScopeDispose(() => {
  disposed = true;
  resetView();
});

// Modal / 弹窗
const [Modal, modalApi] = useVbenModal({
  onOpenChange(isOpen) {
    if (disposed) return;
    resetView();
    if (isOpen) {
      const data = modalApi.getData<DnsGuideData>();
      if (data) {
        guideData.value = data;
        currentStep.value = 0;
      }
    }
  },
  footer: false,
});

/** Copy text / 复制文本 */
function onCopy(text?: string) {
  if (text) {
    copyToClipboard(text);
    message.success($t('admin.tenant.domain.copySuccess'));
  }
}

/** Next step / 下一步 */
function onNext() {
  if (currentStep.value < 2) {
    currentStep.value++;
  }
}

/** Previous step / 上一步 */
function onPrev() {
  if (currentStep.value > 0) {
    currentStep.value--;
  }
}

/** Initiate verification / 发起验证 */
async function onVerify() {
  if (disposed || verifying.value) return;
  if (!guideData.value?.tenantId || !guideData.value?.domainId) {
    modalApi.close();
    return;
  }

  verifying.value = true;
  const owner = { ...guideData.value, generation };
  const ownsView = () =>
    !disposed &&
    generation === owner.generation &&
    guideData.value?.tenantId === owner.tenantId &&
    guideData.value?.domainId === owner.domainId;
  try {
    const result = await admin.verifyTenantDomainApi(
      owner.tenantId,
      owner.domainId,
    );
    if (disposed) return;
    if (result.verificationStatus === 'verified') {
      emits('success');
      if (!ownsView()) return;
      message.success($t('admin.tenant.domain.verifySuccess'));
      modalApi.close();
    } else if (ownsView()) {
      message.warning($t('admin.tenant.domain.verifyFailed'));
    }
  } catch {
  } finally {
    if (ownsView()) verifying.value = false;
  }
}

/** Open modal / 打开弹窗 */
function open(data: DnsGuideData) {
  modalApi.setData(data).open();
}

defineExpose({ open });
</script>

<template>
  <Modal :title="$t('admin.tenant.domain.dnsGuide.title')" class="w-[600px]">
    <template v-if="guideData">
      <!-- 开发环境提示横幅 (仅在 Vite DEV 模式下显示 / Only shown in Vite DEV mode) -->
      <Alert
        v-if="isDev"
        :message="
          $t('admin.tenant.domain.dnsGuide.devModeBanner', {
            domain: guideData.domain,
          })
        "
        type="warning"
        show-icon
        banner
        class="mb-4"
      />

      <!-- 步骤条 -->
      <Steps :current="currentStep" size="small" class="mb-6">
        <Steps.Step :title="$t('admin.tenant.domain.dnsGuide.step1Title')" />
        <Steps.Step :title="$t('admin.tenant.domain.dnsGuide.step2Title')" />
        <Steps.Step :title="$t('admin.tenant.domain.dnsGuide.step3Title')" />
      </Steps>

      <!-- 步骤内容 -->
      <div class="min-h-[200px]">
        <!-- 步骤 1: TXT 记录 -->
        <template v-if="currentStep === 0">
          <Alert
            :message="$t('admin.tenant.domain.dnsGuide.step1Desc')"
            type="info"
            show-icon
            class="mb-4"
          />

          <Descriptions :column="1" bordered size="small">
            <Descriptions.Item
              :label="$t('admin.tenant.domain.dnsGuide.recordType')"
            >
              <Tag color="blue">
                {{ guideData.verificationInfo?.type || 'TXT' }}
              </Tag>
            </Descriptions.Item>
            <Descriptions.Item
              :label="$t('admin.tenant.domain.dnsGuide.hostRecord')"
            >
              <div class="flex items-center justify-between gap-2">
                <code
                  class="break-all rounded bg-accent px-2 py-1 text-xs text-foreground"
                >
                  {{ guideData.verificationInfo?.host || '-' }}
                </code>
                <Button
                  type="link"
                  size="small"
                  @click="onCopy(guideData.verificationInfo?.host || '')"
                >
                  <IconifyIcon icon="lucide:copy" class="size-4" />
                </Button>
              </div>
            </Descriptions.Item>
            <Descriptions.Item
              :label="$t('admin.tenant.domain.dnsGuide.recordValue')"
            >
              <div class="flex items-center justify-between gap-2">
                <code
                  class="break-all rounded bg-accent px-2 py-1 text-xs text-foreground"
                >
                  {{ guideData.verificationInfo?.value || '-' }}
                </code>
                <Button
                  type="link"
                  size="small"
                  @click="onCopy(guideData.verificationInfo?.value || '')"
                >
                  <IconifyIcon icon="lucide:copy" class="size-4" />
                </Button>
              </div>
            </Descriptions.Item>
          </Descriptions>
        </template>

        <!-- 步骤 2: CNAME 记录 -->
        <template v-if="currentStep === 1">
          <Alert
            :message="$t('shared.domain.dnsFqdnHint')"
            type="info"
            class="mb-4"
          />
          <Alert
            :message="$t('admin.tenant.domain.dnsGuide.step2Desc')"
            type="info"
            show-icon
            class="mb-4"
          />

          <Alert
            v-if="!guideData.cnameTarget"
            :message="$t('shared.domain.dnsCnameUnavailable')"
            type="info"
          />
          <Descriptions v-else :column="1" bordered size="small">
            <Descriptions.Item
              :label="$t('admin.tenant.domain.dnsGuide.recordType')"
            >
              <Tag color="green">CNAME</Tag>
            </Descriptions.Item>
            <Descriptions.Item
              :label="$t('admin.tenant.domain.dnsGuide.hostRecord')"
            >
              <div class="flex items-center justify-between gap-2">
                <code
                  class="break-all rounded bg-accent px-2 py-1 text-xs text-foreground"
                >
                  {{ guideData.domain }}
                </code>
                <Button
                  type="link"
                  size="small"
                  @click="onCopy(guideData.domain)"
                >
                  <IconifyIcon icon="lucide:copy" class="size-4" />
                </Button>
              </div>
            </Descriptions.Item>
            <Descriptions.Item
              :label="$t('shared.domain.dnsSuggestedCnameLabel')"
            >
              <div class="flex items-center justify-between gap-2">
                <code
                  class="break-all rounded bg-accent px-2 py-1 text-xs text-foreground"
                >
                  {{ guideData.cnameTarget }}
                </code>
                <Button
                  type="link"
                  size="small"
                  @click="onCopy(guideData.cnameTarget)"
                >
                  <IconifyIcon icon="lucide:copy" class="size-4" />
                </Button>
              </div>
            </Descriptions.Item>
          </Descriptions>
        </template>

        <!-- 步骤 3: 验证 -->
        <template v-if="currentStep === 2">
          <Alert
            :message="$t('admin.tenant.domain.dnsGuide.step3Desc')"
            type="info"
            show-icon
            class="mb-4"
          />

          <div class="rounded-lg border p-4">
            <div class="flex flex-col items-center gap-4 py-4">
              <IconifyIcon
                icon="lucide:shield-check"
                class="size-16 text-primary"
              />
              <div class="text-center">
                <p class="text-base font-medium text-foreground">
                  {{ $t('admin.tenant.domain.dnsGuide.step3Title') }}
                </p>
                <p class="mt-1 text-sm text-muted-foreground">
                  {{ $t('admin.tenant.domain.dnsGuide.verifyHint') }}
                </p>
              </div>
            </div>
          </div>
        </template>
      </div>

      <!-- 底部按钮 -->
      <Spin :spinning="verifying">
        <div class="mt-6 flex justify-between">
          <Button v-if="currentStep > 0" :disabled="verifying" @click="onPrev">
            <IconifyIcon icon="lucide:arrow-left" class="mr-1 size-4" />
            {{ $t('admin.tenant.domain.dnsGuide.prevStep') }}
          </Button>
          <div v-else></div>

          <div class="flex gap-2">
            <Button v-if="currentStep < 2" type="primary" @click="onNext">
              {{ $t('admin.tenant.domain.dnsGuide.nextStep') }}
              <IconifyIcon icon="lucide:arrow-right" class="ml-1 size-4" />
            </Button>
            <Button
              v-else
              v-access:code="['tenant_domain:verify']"
              type="primary"
              :loading="verifying"
              @click="onVerify"
            >
              <IconifyIcon icon="lucide:check" class="mr-1 size-4" />
              {{ $t('admin.tenant.domain.verifyDomain') }}
            </Button>
          </div>
        </div>
      </Spin>
    </template>
  </Modal>
</template>
