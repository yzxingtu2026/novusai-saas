<script lang="ts" setup>
/**
 * Admin Platform Storage Configuration Panel
 * 管理端平台存储配置面板
 *
 * Replaces ConfigForm for platform_storage group, providing:
 * 替代 ConfigForm 渲染 platform_storage 分组，提供：
 * - Driver selector (aware of plugin enable status) / 驱动选择器
 * - Credential form (dynamically switches by driver) / 凭证表单
 * - Connection test button / 连接测试按钮
 * - General storage params (visibility/chunking/limits/extensions, still uses ConfigForm) / 通用存储参数
 *
 * Note: Tenant self-config is now per-tenant (in TenantStorageDrawer), no global switch.
 * 注意：企业自主配置权限改为逐企业控制，不再有全局开关。
 */
import type { ConfigItemMeta } from '#/types/config';
import type { StorageDriverInfo } from '#/types/storage';

import { computed, onActivated, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';

import { IconifyIcon } from '@vben/icons';

import { Alert, Button, Divider, message, Spin } from 'ant-design-vue';

import {
  getAdminConfigGroupDetailApi,
  getStorageDriversApi,
  testStorageConnectionApi,
  updateAdminConfigGroupApi,
} from '#/api/admin/configs';
import { ConfigForm } from '#/components';
import {
  StorageCredentialForm,
  StorageDriverSelector,
} from '#/components/business/storage-config';
import { splitStorageOptions } from '#/components/business/storage-config/options';
import StorageSwitchImpactModal from '#/components/business/storage-migration/StorageSwitchImpactModal.vue';
import { $t } from '#/locales';
import { useAccess } from '#/utils/access';

defineOptions({ name: 'PlatformStoragePanel' });

const router = useRouter();
const { hasAccessByCodes } = useAccess();
const loaded = ref(false);
const canEditStorage = computed(
  () => loaded.value && hasAccessByCodes(['platform_config:update']),
);
const loading = ref(false);
const saving = ref(false);
const testing = ref(false);

// Driver list / 驱动列表
const drivers = ref<StorageDriverInfo[]>([]);
// Currently selected driver / 当前选中的驱动
const selectedDriver = ref<string | undefined>(undefined);
// Credentials / 凭证
const credentials = ref({
  root_path: '',
  base_url: '',
  options: {} as Record<string, unknown>,
});
const credentialsVersion = ref(0);
const savedCredentials = ref<typeof credentials.value>();
const savedCredentialKeys = ref<string[]>([]);

// Impact analysis modal / 影响分析弹窗
const impactModalRef = ref<InstanceType<typeof StorageSwitchImpactModal>>();
const originalDriver = ref<string | undefined>(undefined);
const storedCredentialKeys = computed(() =>
  selectedDriver.value === originalDriver.value
    ? savedCredentialKeys.value
    : [],
);

// General storage params (rendered by ConfigForm) / 通用存储参数
const generalConfigs = ref<ConfigItemMeta[]>([]);
const generalFormRef = ref<InstanceType<typeof ConfigForm>>();

function selectDriver(driver: string | undefined) {
  selectedDriver.value = driver;
  const saved =
    driver === originalDriver.value ? savedCredentials.value : undefined;
  credentials.value = {
    root_path: saved?.root_path ?? '',
    base_url: saved?.base_url ?? '',
    options: { ...saved?.options },
  };
  credentialsVersion.value++;
}

/** Load data / 加载数据 */
async function loadData() {
  if (loading.value) return;
  loading.value = true;
  loaded.value = false;
  try {
    // Load driver list and config details independently / 分别加载驱动列表和配置详情
    let driversData: StorageDriverInfo[] = [];
    try {
      driversData = await getStorageDriversApi();
    } catch (error) {
      console.error('[StoragePanel] getStorageDriversApi failed:', error);
    }
    drivers.value = driversData;

    const groupDetail = await getAdminConfigGroupDetailApi('platform_storage');

    // Extract current values from config details / 从配置详情中提取当前值
    const configs = groupDetail.configs || [];
    const configMap = new Map<string, ConfigItemMeta>();
    for (const c of configs) {
      configMap.set(c.key, c);
    }

    // Driver / 驱动
    const driverConfig = configMap.get('platform_storage_driver');
    const driver = driverConfig?.value;
    if (typeof driver !== 'string' || !driver) return;
    originalDriver.value = driver;

    // Credentials / 凭证
    const rootPath = configMap.get('platform_storage_root_path');
    const baseUrl = configMap.get('platform_storage_base_url');
    const options = splitStorageOptions(
      configMap.get('platform_storage_options')?.value as Record<
        string,
        unknown
      >,
    );
    savedCredentialKeys.value = options.storedCredentialKeys;
    savedCredentials.value = {
      root_path: (rootPath?.value as string) || '',
      base_url: (baseUrl?.value as string) || '',
      options: options.editable,
    };
    selectDriver(originalDriver.value);

    // General params (exclude driver/credential keys + deprecated global switch, rest for ConfigForm) / 通用参数
    const excludeKeys = new Set([
      'platform_storage_base_url',
      'platform_storage_driver',
      'platform_storage_options',
      'platform_storage_root_path',
      // Self-config permission now per-tenant, global switch no longer used / 自主配置权限逐企业控制
      'platform_tenant_storage_self_config_enabled',
    ]);
    generalConfigs.value = configs
      .filter((c) => !excludeKeys.has(c.key))
      .toSorted((a, b) => (a.sort_order || 0) - (b.sort_order || 0));
    loaded.value = true;
  } catch {
    // 请求层显示读取失败，表单继续禁用。
  } finally {
    loading.value = false;
  }
}

/** Save all config (show impact analysis on driver change) / 保存全部配置 */
async function onSave() {
  if (!canEditStorage.value || !loaded.value || saving.value) return;

  // Non-local driver requires Bucket / 非 local 驱动必须填 Bucket
  if (
    selectedDriver.value &&
    selectedDriver.value !== 'local' &&
    !credentials.value.root_path?.trim()
  ) {
    message.warning(
      `${$t('shared.storage.field.bucket')} ${$t('shared.storage.required')}`,
    );
    return;
  }

  // Driver changed → show impact analysis first / 驱动变更先展示影响分析
  if (
    originalDriver.value &&
    selectedDriver.value &&
    originalDriver.value !== selectedDriver.value
  ) {
    impactModalRef.value?.open(originalDriver.value, selectedDriver.value);
    return;
  }

  await doSave();
}

/** Confirm switch after impact analysis / 影响分析后确认切换 */
function onConfirmSwitch() {
  doSave();
}

/** Navigate to migration management page / 跳转到迁移管理页 */
function onGoMigrate(source: string, target: string) {
  router.push({
    path: '/admin/plugins/storage-migration',
    query: { source, target },
  });
}

/** Actual save logic / 实际保存逻辑 */
async function doSave() {
  // 中文: 弹窗确认可能晚于权限撤回，发送写请求前重新检查。
  // EN: A confirmation can outlive its permission, so recheck before writing.
  if (!canEditStorage.value || saving.value) return;

  saving.value = true;
  try {
    // Collect general params / 收集通用参数
    let generalPayload: Record<string, unknown> = {};
    if (generalFormRef.value?.prepareSubmitData) {
      generalPayload = generalFormRef.value.prepareSubmitData();
    }

    // Merge driver + credentials / 合并驱动 + 凭证
    const payload: Record<string, unknown> = {
      ...generalPayload,
      platform_storage_driver: selectedDriver.value || 'local',
      platform_storage_root_path: credentials.value.root_path,
      platform_storage_base_url: credentials.value.base_url,
      platform_storage_options: credentials.value.options,
    };

    await updateAdminConfigGroupApi('platform_storage', payload, {
      showSuccessMessage: true,
    });
    await loadData();
  } finally {
    saving.value = false;
  }
}

/** Test connection / 测试连接 */
async function onTestConnection() {
  if (
    !canEditStorage.value ||
    !selectedDriver.value ||
    selectedDriver.value === 'local'
  ) {
    return;
  }
  testing.value = true;
  try {
    const result = await testStorageConnectionApi({
      driver: selectedDriver.value,
      root_path: credentials.value.root_path,
      base_url: credentials.value.base_url,
      config: credentials.value.options,
    });
    if (result.success) {
      message.success($t('shared.storage.testSuccess'));
    } else {
      message.error(result.errors?.[0] || $t('shared.storage.testFailed'));
    }
  } catch {
    message.error($t('shared.storage.testFailed'));
  } finally {
    testing.value = false;
  }
}

/** Hide credential form when driver is local / 驱动为 local 时不显示凭证表单 */
const showCredentials = computed(
  () => !!selectedDriver.value && selectedDriver.value !== 'local',
);

let isInitialMount = true;
onMounted(() => {
  loadData();
});
onActivated(() => {
  if (isInitialMount) {
    isInitialMount = false;
    return;
  }
  loadData();
});

defineExpose({ loaded, onSave, saving });
</script>

<template>
  <Spin :spinning="loading">
    <Alert
      v-if="!loaded && !loading"
      type="error"
      show-icon
      :message="$t('shared.storage.configLoadFailed')"
    >
      <template #action>
        <Button size="small" @click="loadData">
          {{ $t('shared.common.refresh') }}
        </Button>
      </template>
    </Alert>
    <div v-if="loaded" class="space-y-6">
      <!-- Driver selection / 驱动选择 -->
      <div>
        <div class="mb-2 text-sm font-medium">
          {{ $t('shared.storage.selectDriver') }}
        </div>
        <StorageDriverSelector
          :value="selectedDriver"
          :drivers="drivers"
          :disabled="!canEditStorage"
          :show-local="true"
          @update:value="selectDriver"
        />
      </div>

      <!-- Credential form (shown when not local) / 凭证表单 -->
      <template v-if="showCredentials">
        <Divider />
        <StorageCredentialForm
          :key="credentialsVersion"
          v-model:value="credentials"
          :driver="selectedDriver || null"
          :disabled="!canEditStorage"
          :stored-credential-keys="storedCredentialKeys"
        />
        <!-- Test connection / 测试连接 -->
        <div class="flex gap-3">
          <Button
            :loading="testing"
            :disabled="
              !canEditStorage || !selectedDriver || selectedDriver === 'local'
            "
            @click="onTestConnection"
          >
            <template #icon>
              <IconifyIcon icon="lucide:wifi" />
            </template>
            {{ $t('shared.storage.testConnection') }}
          </Button>
        </div>
      </template>

      <!-- Local mode hint / local 提示 -->
      <Alert
        v-if="selectedDriver === 'local'"
        type="info"
        show-icon
        :message="$t('shared.storage.modeDesc.platform')"
      />

      <!-- General storage params / 通用存储参数 -->
      <template v-if="generalConfigs.length > 0">
        <Divider />
        <ConfigForm
          ref="generalFormRef"
          :configs="generalConfigs"
          :disabled="!canEditStorage"
        />
      </template>
    </div>

    <!-- Storage switch impact analysis modal / 存储切换影响分析弹窗 -->
    <StorageSwitchImpactModal
      v-if="canEditStorage"
      ref="impactModalRef"
      @confirm-switch="onConfirmSwitch"
      @go-migrate="onGoMigrate"
    />
  </Spin>
</template>
