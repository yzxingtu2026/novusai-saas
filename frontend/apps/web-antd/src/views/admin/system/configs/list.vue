<script setup lang="ts">
import type { AdminSslDnsReadiness } from '#/api/admin/configs';
import type { ConfigGroupRequest } from '#/composables/use-config-group-request-owner';
import type {
  ConfigGroupListItemMeta,
  ConfigItemMeta,
  ConfigSubmitPayload,
} from '#/types/config';

import {
  computed,
  nextTick,
  onActivated,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { Page } from '@vben/common-ui';
import { IconifyIcon } from '@vben/icons';

import { Alert, Button, Card, Empty, Modal, Spin } from 'ant-design-vue';

import {
  generateFernetKeyApi,
  getAdminConfigGroupDetailApi,
  getAdminConfigGroupsApi,
  getAdminSslDnsReadinessApi,
  updateAdminConfigGroupApi,
} from '#/api/admin/configs';
import { ConfigForm } from '#/components';
import ConfigGroupSidebar from '#/components/business/config-group-sidebar/index.vue';
import PluginSettingsTabs from '#/components/business/plugin-slots/PluginSettingsTabs.vue';
import { useConfigGroupRequestOwner } from '#/composables/use-config-group-request-owner';
import { $t as t } from '#/locales';
import { usePluginSlotsStore } from '#/stores/plugin-slots';

// Platform storage config dedicated panel / 平台存储配置专用面板
import PlatformStoragePanel from './modules/PlatformStoragePanel.vue';

defineOptions({ name: 'SystemConfigList' });

const CONFIG_GROUP_QUERY_KEY = 'group';
const CONFIG_ITEM_QUERY_KEY = 'config';
const PLATFORM_SSL_GROUP_CODE = 'platform_ssl';
const PLUGIN_SETTINGS_GROUP = 'plugin-settings';
const PLUGIN_SETTINGS_TAB_QUERY_KEY = 'tab';
const route = useRoute();
const router = useRouter();
const slotsStore = usePluginSlotsStore();

const generatingKey = ref(false);
async function onGenerateFernetKey(setValue: (v: string) => void) {
  generatingKey.value = true;
  try {
    const result = await generateFernetKeyApi();
    setValue(result.key);
  } catch {
  } finally {
    generatingKey.value = false;
  }
}

const groups = ref<ConfigGroupListItemMeta[]>([]);
const activeGroup = ref<string>('');
const configs = ref<ConfigItemMeta[]>([]);
const dnsReadiness = ref<AdminSslDnsReadiness | null>(null);
const groupLoading = ref(false);
interface ConfigFormExpose {
  isDirty: () => boolean;
  prepareSubmitData: () => ConfigSubmitPayload;
  validate: () => Promise<void>;
}

const formRef = ref<ConfigFormExpose>();
const storagePanelRef = ref<{
  onSave: () => Promise<void>;
  saving: { value: boolean };
}>();
const requestOwner = useConfigGroupRequestOwner({
  activeGroup: () => activeGroup.value,
  onInvalidate: () => {
    configs.value = [];
    dnsReadiness.value = null;
    groupLoading.value = false;
  },
});
const { loading, saving, ready: formReady } = requestOwner;
const hasPluginSettings = computed(() => slotsStore.settingsTabs.length > 0);
const isPluginSettingsGroup = computed(
  () => activeGroup.value === PLUGIN_SETTINGS_GROUP,
);

function getQueryStringParam(key: string): string {
  const value = route.query[key];
  if (Array.isArray(value)) return value[0] ? String(value[0]) : '';
  return value ? String(value) : '';
}

function getRequestedGroupCode(): string {
  return getQueryStringParam(CONFIG_GROUP_QUERY_KEY);
}

function getRequestedConfigKey(): string {
  return getQueryStringParam(CONFIG_ITEM_QUERY_KEY);
}

function getRequestedPluginSettingsTab(): string {
  const value = route.query[PLUGIN_SETTINGS_TAB_QUERY_KEY];
  if (Array.isArray(value)) return value[0] ? String(value[0]) : '';
  return value ? String(value) : '';
}

function getResolvedRequestedGroupCode(): string | undefined {
  const requestedGroupCode = getRequestedGroupCode();
  if (!requestedGroupCode) return undefined;
  if (requestedGroupCode === PLUGIN_SETTINGS_GROUP) {
    return hasPluginSettings.value ? PLUGIN_SETTINGS_GROUP : undefined;
  }
  return groups.value.some((group) => group.code === requestedGroupCode)
    ? requestedGroupCode
    : undefined;
}

async function syncRouteSelection(groupCode: string, configKey?: string) {
  const currentGroupCode = getRequestedGroupCode();
  const currentConfigKey = getRequestedConfigKey();
  const nextConfigKey = configKey ?? '';
  if (currentGroupCode === groupCode && currentConfigKey === nextConfigKey) {
    return;
  }

  const query: Record<string, null | string | string[] | undefined> = {
    ...route.query,
    [CONFIG_GROUP_QUERY_KEY]: groupCode,
  };
  if (groupCode !== PLUGIN_SETTINGS_GROUP) {
    Reflect.deleteProperty(query, PLUGIN_SETTINGS_TAB_QUERY_KEY);
  }
  if (configKey) {
    query[CONFIG_ITEM_QUERY_KEY] = configKey;
  } else {
    Reflect.deleteProperty(query, CONFIG_ITEM_QUERY_KEY);
  }

  await router.replace({ hash: route.hash, path: route.path, query });
}

async function scrollToConfigItem(
  configKey: string,
  request: ConfigGroupRequest,
) {
  await nextTick();
  if (
    !requestOwner.isCurrent(request) ||
    !formReady.value ||
    request.group !== getRequestedGroupCode() ||
    configKey !== getRequestedConfigKey()
  )
    return;
  const target = document.querySelector<HTMLElement>(
    `#config-item-${CSS.escape(configKey)}`,
  );
  target?.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

async function focusRequestedConfig(request: ConfigGroupRequest) {
  const requestedConfigKey = getRequestedConfigKey();
  if (
    !requestOwner.isCurrent(request) ||
    !formReady.value ||
    !requestedConfigKey ||
    request.group !== getRequestedGroupCode() ||
    !configs.value.some((cfg) => cfg.key === requestedConfigKey)
  ) {
    return;
  }
  await scrollToConfigItem(requestedConfigKey, request);
}

async function applyRouteSelection() {
  if (!requestOwner.capturePage()) return;
  const requestedGroupCode = getResolvedRequestedGroupCode();
  if (!requestedGroupCode) return;
  const requestedConfigKey = getRequestedConfigKey() || undefined;
  if (requestedGroupCode !== activeGroup.value) {
    await activateGroup(requestedGroupCode, {
      configKey: requestedConfigKey,
      syncRoute: false,
    });
    return;
  }
  if (requestedConfigKey) {
    const request = requestOwner.current();
    if (request) await focusRequestedConfig(request);
  }
}

// Currently selected group data / 当前选中的分组数据
const activeGroupData = computed(() =>
  groups.value.find((g) => g.code === activeGroup.value),
);

// Get group name (prefer name, then name_key translation, fallback to code) / 获取分组名称
function getGroupName(g: ConfigGroupListItemMeta): string {
  // 1. Use name field directly / 直接使用 name 字段
  if (g.name) return g.name;
  // 2. Use name_key translation / 使用 name_key 翻译
  if (g.name_key) {
    const translated = t(g.name_key);
    if (translated !== g.name_key) return translated;
  }
  // 3. Fallback: try shared.config.group.{code} format / 尝试使用此格式
  const fallbackKey = `shared.config.group.${g.code}`;
  const fallbackTranslated = t(fallbackKey);
  if (fallbackTranslated !== fallbackKey) return fallbackTranslated;
  // 4. Final fallback to code / 最后 fallback 到 code
  return g.code;
}

// Get group description / 获取分组描述
function getGroupDesc(g: ConfigGroupListItemMeta): string {
  // 1. Use description field directly / 直接使用 description 字段
  if (g.description) return g.description;
  // 2. Use description_key translation / 使用 description_key 翻译
  if (g.description_key) {
    const translated = t(g.description_key);
    if (translated !== g.description_key) return translated;
  }
  // 3. Fallback: try shared.config.group_desc.{code} format / 尝试使用此格式
  const fallbackKey = `shared.config.group_desc.${g.code}`;
  const fallbackTranslated = t(fallbackKey);
  if (fallbackTranslated !== fallbackKey) return fallbackTranslated;
  return '';
}

// Groups sorted by sort_order / 按 sort_order 排序的分组列表
const sortedGroups = computed(() =>
  groups.value.toSorted((a, b) => (a.sort_order || 0) - (b.sort_order || 0)),
);

const groupNavItems = computed(() => [
  ...sortedGroups.value.map((group) => ({
    ...group,
    displayDesc: getGroupDesc(group),
    displayName: getGroupName(group),
  })),
  ...(hasPluginSettings.value
    ? [
        {
          code: PLUGIN_SETTINGS_GROUP,
          config_count: 0,
          displayDesc: '',
          displayName: t('shared.config.page.plugin_settings'),
          icon: 'lucide:puzzle',
          sort_order: Number.MAX_SAFE_INTEGER,
        },
      ]
    : []),
]);

async function activateGroup(
  code: string,
  options?: { configKey?: string; syncRoute?: boolean },
) {
  if (code === PLUGIN_SETTINGS_GROUP && !hasPluginSettings.value) return;
  const request = requestOwner.select(
    code,
    !['platform_storage', PLUGIN_SETTINGS_GROUP].includes(code),
  );
  if (!request) return;
  activeGroup.value = code;
  configs.value = [];
  dnsReadiness.value = null;
  if (options?.syncRoute !== false) {
    await syncRouteSelection(code, options?.configKey);
  }
  if (!requestOwner.isCurrent(request)) return;
  if (['platform_storage', PLUGIN_SETTINGS_GROUP].includes(code)) {
    return;
  }
  await loadGroupDetail(request);
}

async function loadGroups() {
  const owner = requestOwner.capturePage();
  if (!owner) return;
  groupLoading.value = true;
  try {
    const result = await getAdminConfigGroupsApi();
    if (!requestOwner.isPageCurrent(owner)) return;
    groups.value = result;
    if (groups.value.length > 0 || hasPluginSettings.value) {
      // Pick first group by sort_order / 按 sort_order 取第一个组
      const sorted = groups.value.toSorted(
        (a, b) => (a.sort_order || 0) - (b.sort_order || 0),
      );
      const firstGroup = sorted[0];
      const requestedGroupCode = getResolvedRequestedGroupCode();
      const initialGroupCode =
        requestedGroupCode || firstGroup?.code || PLUGIN_SETTINGS_GROUP;
      await activateGroup(initialGroupCode, {
        configKey:
          requestedGroupCode === initialGroupCode
            ? getRequestedConfigKey() || undefined
            : undefined,
      });
    }
  } finally {
    if (requestOwner.isPageCurrent(owner)) groupLoading.value = false;
  }
}

async function loadGroupDetail(request: ConfigGroupRequest) {
  if (!requestOwner.startLoad(request)) return;
  configs.value = [];
  dnsReadiness.value = null;
  try {
    const detailPromise = getAdminConfigGroupDetailApi(request.group);
    const readinessPromise =
      request.group === PLATFORM_SSL_GROUP_CODE
        ? getAdminSslDnsReadinessApi({
            showCodeMessage: false,
            showErrorMessage: false,
          }).catch(() => null)
        : Promise.resolve(null);
    const [detail, readiness] = await Promise.all([
      detailPromise,
      readinessPromise,
    ]);
    if (!requestOwner.isCurrent(request)) return;
    configs.value = (detail.configs || []).toSorted(
      (a, b) => (a.sort_order || 0) - (b.sort_order || 0),
    );
    dnsReadiness.value = readiness;
    requestOwner.acceptLoad(request);
    await focusRequestedConfig(request);
  } finally {
    requestOwner.finishLoad(request);
  }
}

async function onSelectGroup(code: string) {
  const request = requestOwner.current();
  if (!request) return;
  if (code === activeGroup.value) return;
  const form = formRef.value;
  // Check if form has modifications / 检查表单是否有修改
  if (form?.isDirty?.()) {
    Modal.confirm({
      title: t('shared.config.page.unsaved_title'),
      content: t('shared.config.page.unsaved_content'),
      okText: t('shared.common.confirm'),
      cancelText: t('shared.common.cancel'),
      onOk: async () => {
        if (!requestOwner.isCurrent(request) || formRef.value !== form) return;
        await activateGroup(code);
      },
    });
  } else {
    await activateGroup(code);
  }
}

async function onSave() {
  if (!requestOwner.current()) return;
  if (activeGroup.value === 'platform_storage') {
    await storagePanelRef.value?.onSave();
    return;
  }
  const form = formRef.value;
  if (!form) return;
  const owner = requestOwner.beginSave();
  if (!owner) return;
  try {
    await form.validate();
    if (!requestOwner.ownsSave(owner) || formRef.value !== form) return;
    const payload = form.prepareSubmitData();
    await updateAdminConfigGroupApi(owner.request.group, payload, {
      showSuccessMessage: true,
    });
    // Reload to reflect latest values / 重新加载以反显最新值
    if (!requestOwner.ownsSave(owner) || formRef.value !== form) return;
    await loadGroupDetail(owner.request);
  } catch {
    // Error already handled and displayed by request interceptor / 错误已由拦截器处理
  } finally {
    requestOwner.finishSave(owner);
  }
}

// Browser close/refresh reminder / 浏览器关闭刷新提醒
function beforeUnloadHandler(e: BeforeUnloadEvent) {
  if (formRef.value?.isDirty?.()) {
    e.preventDefault();
    e.returnValue = '';
  }
}
let isInitialMount = true;
onMounted(() => {
  loadGroups();
  window.addEventListener('beforeunload', beforeUnloadHandler);
});
onActivated(() => {
  if (isInitialMount) {
    isInitialMount = false;
    return;
  }
  if (groups.value.length === 0) {
    void loadGroups();
    return;
  }
  const requestedGroupCode = getResolvedRequestedGroupCode();
  if (requestedGroupCode) {
    activateGroup(requestedGroupCode, {
      configKey: getRequestedConfigKey() || undefined,
      syncRoute: false,
    });
    return;
  }
  if (activeGroup.value) {
    void activateGroup(activeGroup.value, { syncRoute: false });
  }
});
watch(
  () => [
    route.query[CONFIG_GROUP_QUERY_KEY],
    route.query[CONFIG_ITEM_QUERY_KEY],
    route.query[PLUGIN_SETTINGS_TAB_QUERY_KEY],
  ],
  () => {
    void applyRouteSelection();
  },
);
watch(hasPluginSettings, (available) => {
  if (!requestOwner.capturePage()) return;
  if (!available && isPluginSettingsGroup.value) {
    const fallbackGroup = groups.value[0]?.code;
    if (fallbackGroup) void activateGroup(fallbackGroup);
  } else if (
    available &&
    !isPluginSettingsGroup.value &&
    getRequestedGroupCode() === PLUGIN_SETTINGS_GROUP
  ) {
    void activateGroup(PLUGIN_SETTINGS_GROUP);
  }
});
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', beforeUnloadHandler);
});
</script>

<template>
  <Page auto-content-height>
    <div
      class="relative z-0 flex h-full flex-col gap-4 overflow-hidden md:flex-row"
    >
      <ConfigGroupSidebar
        :groups="groupNavItems"
        :active-group="activeGroup"
        :loading="groupLoading"
        @select="onSelectGroup"
      />

      <!-- Right: Config form / 右侧配置表单 -->
      <Card
        class="min-w-0 flex-1 overflow-hidden"
        :body-style="{
          padding: '16px 24px',
          height: 'calc(100% - 57px)',
          overflow: 'auto',
        }"
      >
        <template #title>
          <span>{{
            isPluginSettingsGroup
              ? t('shared.config.page.plugin_settings')
              : activeGroupData
                ? getGroupName(activeGroupData)
                : ''
          }}</span>
        </template>
        <template #extra>
          <Button
            v-if="!isPluginSettingsGroup"
            type="primary"
            v-access:code="['platform_config:update']"
            :loading="
              activeGroup === 'platform_storage'
                ? storagePanelRef?.saving?.value
                : saving
            "
            :disabled="
              !activeGroup ||
              (activeGroup !== 'platform_storage' &&
                (!formReady || loading || saving))
            "
            @click="onSave"
          >
            <template #icon>
              <IconifyIcon icon="lucide:save" />
            </template>
            {{ t('shared.common.save') }}
          </Button>
        </template>

        <Spin :spinning="loading">
          <!-- platform_storage group uses dedicated storage config panel / 专用存储配置面板 -->
          <PlatformStoragePanel
            v-if="activeGroup === 'platform_storage'"
            ref="storagePanelRef"
          />
          <PluginSettingsTabs
            v-else-if="isPluginSettingsGroup"
            :preferred-tab="getRequestedPluginSettingsTab()"
          />
          <div v-else-if="activeGroup && formReady" class="max-w-[800px]">
            <Alert
              v-if="activeGroup === PLATFORM_SSL_GROUP_CODE && dnsReadiness"
              class="mb-4"
              :type="dnsReadiness.ready ? 'success' : 'warning'"
              show-icon
              :message="dnsReadiness.summary"
            >
              <template v-if="dnsReadiness.issues.length > 0" #description>
                <ul class="mb-0 pl-5">
                  <li
                    v-for="issue in dnsReadiness.issues"
                    :key="issue.code"
                    class="leading-6"
                  >
                    {{ issue.message }}
                  </li>
                </ul>
              </template>
            </Alert>
            <ConfigForm ref="formRef" :configs="configs">
              <template #generate-ssl_private_key_encryption_key="{ setValue }">
                <Button
                  size="small"
                  :loading="generatingKey"
                  @click="onGenerateFernetKey(setValue)"
                >
                  <IconifyIcon icon="lucide:key" class="mr-1 size-3" />
                  {{ t('shared.config.generate_key') }}
                </Button>
              </template>
            </ConfigForm>
          </div>
          <Empty
            v-else-if="!activeGroup"
            :description="t('shared.config.page.select_group')"
            class="py-16"
          />
        </Spin>
      </Card>
    </div>
  </Page>
</template>
