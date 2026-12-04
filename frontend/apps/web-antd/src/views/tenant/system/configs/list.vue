<script setup lang="ts">
import type { ConfigFormExpose } from '#/components/business/config-form/types';
import type { ConfigGroupRequest } from '#/composables/use-config-group-request-owner';
import type { ConfigGroupListItemMeta, ConfigItemMeta } from '#/types/config';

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

import { Button, Card, Empty, Modal, Spin } from 'ant-design-vue';

import {
  getTenantConfigGroupDetailApi,
  getTenantConfigGroupsApi,
  updateTenantConfigGroupApi,
} from '#/api/tenant/configs';
import { ConfigForm } from '#/components';
import ConfigGroupSidebar from '#/components/business/config-group-sidebar/index.vue';
import PluginSettingsTabs from '#/components/business/plugin-slots/PluginSettingsTabs.vue';
import { useConfigGroupRequestOwner } from '#/composables/use-config-group-request-owner';
import { useConfigPluginSettings } from '#/composables/use-config-plugin-settings';
import {
  PLUGIN_SETTINGS_GROUP,
  PLUGIN_SETTINGS_TAB_QUERY_KEY,
} from '#/features/wecom-admin-login/settings-navigation';
import { $t as t } from '#/locales';

// Storage config dedicated page (lazy-loaded) / 存储配置专用页面
import TenantStoragePanel from '../storage/index.vue';

defineOptions({ name: 'TenantConfigList' });

const CONFIG_GROUP_QUERY_KEY = 'group';
const CONFIG_ITEM_QUERY_KEY = 'config';
const route = useRoute();
const router = useRouter();

const groups = ref<ConfigGroupListItemMeta[]>([]);
const activeGroup = ref<string>('');
const configs = ref<ConfigItemMeta[]>([]);
const groupLoading = ref(false);
const formRef = ref<ConfigFormExpose>();
const requestOwner = useConfigGroupRequestOwner({
  activeGroup: () => activeGroup.value,
  onInvalidate: () => {
    configs.value = [];
    groupLoading.value = false;
  },
});
const { loading, saving, ready: formReady } = requestOwner;
const {
  canReadConfigGroups,
  hasPluginSettings,
  isPluginSettingsGroup,
  pluginSettingsNavItem,
  pluginSettingsTabs,
  selectPluginSettingsTab,
} = useConfigPluginSettings('tenant', activeGroup);

// Currently selected group data / 当前选中的分组数据
const activeGroupData = computed(() =>
  groups.value.find((g) => g.code === activeGroup.value),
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

function getResolvedRequestedGroupCode(): string | undefined {
  const requestedGroupCode = getRequestedGroupCode();
  if (!requestedGroupCode) return undefined;
  if (requestedGroupCode === PLUGIN_SETTINGS_GROUP) {
    return hasPluginSettings.value ? PLUGIN_SETTINGS_GROUP : undefined;
  }
  return canReadConfigGroups.value &&
    groups.value.some((group) => group.code === requestedGroupCode)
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

// Get group name (prefer name, then name_key translation, fallback to code) / 获取分组名称
function getGroupName(g: ConfigGroupListItemMeta): string {
  if (g.name) return g.name;
  if (g.name_key) {
    const translated = t(g.name_key);
    if (translated !== g.name_key) return translated;
  }
  const fallbackKey = `shared.config.group.${g.code}`;
  const fallbackTranslated = t(fallbackKey);
  if (fallbackTranslated !== fallbackKey) return fallbackTranslated;
  return g.code;
}

// Get group description / 获取分组描述
function getGroupDesc(g: ConfigGroupListItemMeta): string {
  if (g.description) return g.description;
  if (g.description_key) {
    const translated = t(g.description_key);
    if (translated !== g.description_key) return translated;
  }
  const fallbackKey = `shared.config.group.${g.code}.desc`;
  const fallbackTranslated = t(fallbackKey);
  if (fallbackTranslated !== fallbackKey) return fallbackTranslated;
  return '';
}

// Groups sorted by sort_order / 按 sort_order 排序的分组列表
const sortedGroups = computed(() =>
  groups.value.toSorted((a, b) => (a.sort_order || 0) - (b.sort_order || 0)),
);

const defaultGroupCode = computed(
  () =>
    (canReadConfigGroups.value && sortedGroups.value[0]?.code) ||
    (hasPluginSettings.value ? PLUGIN_SETTINGS_GROUP : ''),
);

const groupNavItems = computed(() => {
  const items = canReadConfigGroups.value
    ? sortedGroups.value.map((group) => ({
        code: group.code,
        displayDesc: getGroupDesc(group),
        displayName: getGroupName(group),
        icon: group.icon,
      }))
    : [];
  if (hasPluginSettings.value) {
    items.push(pluginSettingsNavItem.value);
  }
  return items;
});

async function activateGroup(
  code: string,
  options?: { configKey?: string; syncRoute?: boolean },
) {
  if (code === PLUGIN_SETTINGS_GROUP && !hasPluginSettings.value) return;
  if (code && code !== PLUGIN_SETTINGS_GROUP && !canReadConfigGroups.value)
    return;
  const fetchGroup =
    !!code && ![PLUGIN_SETTINGS_GROUP, 'tenant_storage'].includes(code);
  const request = requestOwner.select(code, fetchGroup);
  if (!request) return;
  activeGroup.value = code;
  configs.value = [];
  if (options?.syncRoute !== false) {
    await syncRouteSelection(code, options?.configKey);
  }
  if (!requestOwner.isCurrent(request) || !fetchGroup) return;
  await loadGroupDetail(request);
}

async function loadGroups() {
  const owner = requestOwner.capturePage();
  if (!owner) return;
  if (!canReadConfigGroups.value) {
    await activateGroup(defaultGroupCode.value, {
      syncRoute: !!defaultGroupCode.value,
    });
    return;
  }
  groupLoading.value = true;
  try {
    const result = await getTenantConfigGroupsApi();
    if (!requestOwner.isPageCurrent(owner) || !canReadConfigGroups.value)
      return;
    groups.value = result;
    const requestedGroupCode = getResolvedRequestedGroupCode();
    const initialGroupCode = requestedGroupCode || defaultGroupCode.value;
    if (initialGroupCode && initialGroupCode !== activeGroup.value) {
      await activateGroup(initialGroupCode, {
        configKey:
          requestedGroupCode === initialGroupCode
            ? getRequestedConfigKey() || undefined
            : undefined,
        // Keep a plugin deep link while the host resolves its slots.
        syncRoute:
          getRequestedGroupCode() !== PLUGIN_SETTINGS_GROUP ||
          !!requestedGroupCode,
      });
    }
  } catch {
    // The regular config request handles its own error. Plugin tabs load their own data.
    if (
      requestOwner.isPageCurrent(owner) &&
      getResolvedRequestedGroupCode() === PLUGIN_SETTINGS_GROUP &&
      !isPluginSettingsGroup.value
    ) {
      await activateGroup(PLUGIN_SETTINGS_GROUP, { syncRoute: false });
    }
  } finally {
    if (requestOwner.isPageCurrent(owner)) groupLoading.value = false;
  }
}

async function loadGroupDetail(request: ConfigGroupRequest) {
  if (!canReadConfigGroups.value || !requestOwner.startLoad(request)) return;
  configs.value = [];
  try {
    const detail = await getTenantConfigGroupDetailApi(request.group);
    if (!canReadConfigGroups.value || !requestOwner.isCurrent(request)) return;
    configs.value = (detail.configs || []).toSorted(
      (a, b) => (a.sort_order || 0) - (b.sort_order || 0),
    );
    requestOwner.acceptLoad(request);
    await focusRequestedConfig(request);
  } finally {
    requestOwner.finishLoad(request);
  }
}

async function onSelectGroup(code: string) {
  const owner = requestOwner.capturePage();
  if (!owner || code === activeGroup.value) return;
  if (isPluginSettingsGroup.value) {
    await syncRouteSelection(code);
    return;
  }
  const request = requestOwner.current();
  const form = formRef.value;
  // Check if form has modifications / 检查表单是否有修改
  if (form?.isDirty?.()) {
    Modal.confirm({
      title: t('shared.config.page.unsaved_title'),
      content: t('shared.config.page.unsaved_content'),
      okText: t('shared.common.confirm'),
      cancelText: t('shared.common.cancel'),
      onOk: async () => {
        if (
          !requestOwner.isPageCurrent(owner) ||
          !requestOwner.isCurrent(request) ||
          formRef.value !== form
        )
          return;
        await activateGroup(code);
      },
    });
  } else {
    await activateGroup(code);
  }
}

async function onSave() {
  if (!canReadConfigGroups.value) return;
  const form = formRef.value;
  if (!form) return;
  const owner = requestOwner.beginSave();
  if (!owner) return;
  try {
    await form.validate();
    if (
      !canReadConfigGroups.value ||
      !requestOwner.ownsSave(owner) ||
      formRef.value !== form
    )
      return;
    const payload = form.prepareSubmitData();
    await updateTenantConfigGroupApi(owner.request.group, payload, {
      showSuccessMessage: true,
    });
    if (!requestOwner.ownsSave(owner) || formRef.value !== form) return;
    await loadGroupDetail(owner.request);
  } catch {
    // Error already handled by request interceptor / 错误已由拦截器处理
  } finally {
    requestOwner.finishSave(owner);
  }
}

function beforeUnloadHandler(e: BeforeUnloadEvent) {
  if (formRef.value?.isDirty?.()) {
    e.preventDefault();
    e.returnValue = '';
  }
}
onMounted(() => {
  loadGroups();
  window.addEventListener('beforeunload', beforeUnloadHandler);
});
let isInitialMount = true;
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
  if (isPluginSettingsGroup.value && !hasPluginSettings.value) {
    void activateGroup(defaultGroupCode.value);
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
  ],
  () => {
    void applyRouteSelection();
  },
);
watch(hasPluginSettings, (available) => {
  if (!requestOwner.capturePage()) return;
  if (!available && isPluginSettingsGroup.value) {
    void activateGroup(defaultGroupCode.value);
  } else if (
    available &&
    !isPluginSettingsGroup.value &&
    (!canReadConfigGroups.value ||
      getRequestedGroupCode() === PLUGIN_SETTINGS_GROUP)
  ) {
    void onSelectGroup(PLUGIN_SETTINGS_GROUP);
  }
});
watch(canReadConfigGroups, (allowed) => {
  if (!requestOwner.capturePage()) return;
  if (!allowed) {
    groups.value = [];
    groupLoading.value = false;
  }
  void loadGroups();
});
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', beforeUnloadHandler);
});
</script>

<template>
  <Page auto-content-height>
    <div class="flex h-full flex-col gap-4 overflow-hidden md:flex-row">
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
          <!-- Storage group save button managed inside storage component, hidden here / 存储配置组保存按钮在存储组件内部管理 -->
          <Button
            v-if="
              canReadConfigGroups &&
              activeGroup !== 'tenant_storage' &&
              !isPluginSettingsGroup
            "
            type="primary"
            v-access:code="['tenant_config:update']"
            :loading="saving"
            :disabled="!formReady || loading || saving"
            @click="onSave"
          >
            <template #icon>
              <IconifyIcon icon="lucide:save" />
            </template>
            {{ t('shared.common.save') }}
          </Button>
        </template>

        <Spin :spinning="loading">
          <!-- tenant_storage group uses dedicated storage config component / 专用存储配置组件 -->
          <TenantStoragePanel
            v-if="canReadConfigGroups && activeGroup === 'tenant_storage'"
          />
          <PluginSettingsTabs
            v-else-if="isPluginSettingsGroup"
            :preferred-tab="getQueryStringParam(PLUGIN_SETTINGS_TAB_QUERY_KEY)"
            :tabs="pluginSettingsTabs"
            @select="selectPluginSettingsTab"
          />
          <div
            v-else-if="canReadConfigGroups && activeGroup && formReady"
            class="max-w-[800px]"
          >
            <ConfigForm ref="formRef" :configs="configs" />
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
