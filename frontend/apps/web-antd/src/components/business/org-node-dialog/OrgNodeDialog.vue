<script setup lang="ts">
import type { FormInstance, RadioChangeEvent } from 'ant-design-vue';

import type { OrgNodeFormData } from './types';

import type { OrgNodeType } from '#/api/admin/organization';
import type { PermissionNode } from '#/api/admin/permission';

import { computed, ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

import {
  Alert,
  Checkbox,
  Form,
  FormItem,
  Input,
  InputNumber,
  Modal,
  Radio,
  RadioGroup,
  Select,
  SelectOption,
  Spin,
  Switch,
  Textarea,
  TreeSelect,
} from 'ant-design-vue';

import {
  createOrganizationNodeApi,
  getOrganizationNodeDetailApi,
  getOrganizationTreeApi,
  updateOrganizationNodeApi,
} from '#/api/admin/organization';
import { getPermissionTreeApi } from '#/api/admin/permission';
import {
  createTenantOrganizationNodeApi,
  getTenantOrganizationNodeDetailApi,
  getTenantOrganizationTreeApi,
  updateTenantOrganizationNodeApi,
} from '#/api/tenant/organization';
import { getTenantPermissionTreeApi } from '#/api/tenant/permission';
import {
  getAllPermissionIds,
  PermissionSelector,
} from '#/components/business/permission-selector';
import { $t } from '#/locales';

import {
  getGrantablePermissionIds,
  getUnavailablePermissionIds,
  requirePermissionIds,
} from './permission-boundary';
import {
  formRules,
  getAllowedChildTypes,
  getDefaultAllowMembers,
  getLeaderScopeOptions,
  getNodeTypeOptions,
} from './types';

type DeptTreeOption = {
  children?: DeptTreeOption[];
  title: string;
  value: number;
};

const props = withDefaults(
  defineProps<{
    apiPrefix?: 'admin' | 'tenant';
    canAssignPermissions?: boolean;
    initialData?: Partial<OrgNodeFormData>;
    mode?: 'create' | 'edit';
    nodeId?: null | number;
    open?: boolean;
    parentId?: null | number;
    parentName?: string;
    parentType?: null | OrgNodeType;
  }>(),
  {
    open: false,
    mode: 'create',
    parentId: null,
    parentType: null,
    parentName: '',
    nodeId: null,
    canAssignPermissions: true,
    initialData: undefined,
    apiPrefix: 'admin',
  },
);

const emit = defineEmits<{
  (e: 'cancel'): void;
  (e: 'success', node: { id: number; name: string; type: OrgNodeType }): void;
  (e: 'update:open', value: boolean): void;
}>();

const formRef = ref<FormInstance>();
const loading = ref(false);
const submitting = ref(false);
const deptTreeLoading = ref(false);
const deptTreeData = ref<DeptTreeOption[]>([]);
const permissionLoadFailed = ref(false);
const permissionEditorUnavailable = ref(false);
const parentPermissionsChanged = ref(false);
const currentParentId = ref<null | number>(null);
const permissionCatalog = ref<PermissionNode[]>([]);
const parentPermissionIds = ref<Set<number>>(new Set());
const currentGrants = ref<Map<number, string>>(new Map());
const inactivePermissionIds = ref<number[]>([]);
let formGeneration = 0;

const formData = ref<OrgNodeFormData>({
  name: '',
  description: '',
  type: 'department',
  allowMembers: false,
  isActive: true,
  sortOrder: 0,
  permissionIds: [],
  dataScope: 'self',
  customDeptIds: [],
});

const leaderScopeOptions = computed(() => getLeaderScopeOptions());
const showCustomDeptSelector = computed(
  () => formData.value.dataScope === 'custom',
);
const grantablePermissionIds = computed(() =>
  getGrantablePermissionIds(
    permissionCatalog.value,
    currentParentId.value === null ? null : parentPermissionIds.value,
  ),
);
const unavailablePermissionIds = computed(() =>
  getUnavailablePermissionIds(
    permissionCatalog.value,
    currentParentId.value === null ? null : parentPermissionIds.value,
    new Set(currentGrants.value.keys()),
  ),
);
const visiblePermissionIds = computed(
  () => new Set(getAllPermissionIds(permissionCatalog.value)),
);
const hasPreviousParentGrants = computed(
  () =>
    currentParentId.value !== null &&
    [...currentGrants.value.keys()].some(
      (id) => !parentPermissionIds.value.has(id),
    ),
);
const grantsOutsideCatalog = computed(() =>
  [...currentGrants.value].filter(
    ([id]) => !visiblePermissionIds.value.has(id),
  ),
);
const treeSelection = computed({
  get: () =>
    formData.value.permissionIds.filter((id) =>
      visiblePermissionIds.value.has(id),
    ),
  set(ids: number[]) {
    formData.value.permissionIds = [
      ...ids.filter(
        (id) =>
          visiblePermissionIds.value.has(id) &&
          (grantablePermissionIds.value.has(id) || currentGrants.value.has(id)),
      ),
      ...formData.value.permissionIds.filter(
        (id) =>
          currentGrants.value.has(id) && !visiblePermissionIds.value.has(id),
      ),
    ];
  },
});

const formRulesWithScope = computed(() => ({
  ...formRules,
  customDeptIds: [
    {
      validator: (_rule: unknown, value: number[]) => {
        if (
          formData.value.dataScope === 'custom' &&
          (!value || value.length === 0)
        ) {
          return Promise.reject(
            $t('shared.orgNode.validation.customScopeRequired'),
          );
        }
        return Promise.resolve();
      },
      trigger: 'change' as const,
    },
  ],
}));

const api = computed(() => {
  if (props.apiPrefix === 'tenant') {
    return {
      createNode: createTenantOrganizationNodeApi,
      getNodeDetail: getTenantOrganizationNodeDetailApi,
      getTree: getTenantOrganizationTreeApi,
      updateNode: updateTenantOrganizationNodeApi,
    };
  }

  return {
    createNode: createOrganizationNodeApi,
    getNodeDetail: getOrganizationNodeDetailApi,
    getTree: getOrganizationTreeApi,
    updateNode: updateOrganizationNodeApi,
  };
});

const dialogTitle = computed(() => {
  if (props.mode === 'edit') {
    return $t('shared.orgNode.editNode');
  }
  if (props.parentName) {
    return $t('shared.orgNode.createChildNode', { parent: props.parentName });
  }
  return $t('shared.orgNode.createRootNode');
});

const allowedTypes = computed(() => {
  return props.mode === 'edit'
    ? [formData.value.type]
    : getAllowedChildTypes(props.parentType);
});

const typeOptions = computed(() => getNodeTypeOptions(allowedTypes.value));
const canCreateChild = computed(() => allowedTypes.value.length > 0);

async function loadDeptTree(generation: number) {
  deptTreeLoading.value = true;
  try {
    const nodes = await api.value.getTree();
    const buildTree = (
      items: Array<{
        children?: unknown[];
        id: number;
        name: string;
        type?: string;
      }>,
    ): DeptTreeOption[] => {
      return items
        .filter((item) => item.type === 'department')
        .map((item) => ({
          title: item.name,
          value: item.id,
          children: item.children
            ? buildTree(
                item.children as Array<{
                  children?: unknown[];
                  id: number;
                  name: string;
                  type?: string;
                }>,
              )
            : undefined,
        }));
    };

    if (generation === formGeneration) {
      deptTreeData.value = buildTree(nodes as never);
    }
  } catch {
    if (generation === formGeneration) deptTreeData.value = [];
  } finally {
    if (generation === formGeneration) deptTreeLoading.value = false;
  }
}

function toggleExistingGrant(id: number, checked: boolean) {
  if (loading.value || submitting.value) return;
  const ids = new Set(formData.value.permissionIds);
  if (checked) {
    ids.add(id);
  } else {
    ids.delete(id);
  }
  formData.value.permissionIds = [...ids];
}

function resetForm() {
  const initialType = allowedTypes.value[0] || 'department';
  formData.value = {
    name: '',
    description: '',
    type: initialType,
    allowMembers: getDefaultAllowMembers(initialType),
    isActive: true,
    sortOrder: 0,
    permissionIds: [],
    dataScope: 'self',
    customDeptIds: [],
  };
  formRef.value?.resetFields();
}

function handleTypeChange(type: OrgNodeType) {
  formData.value.allowMembers = getDefaultAllowMembers(type);
}

function handleClose() {
  emit('update:open', false);
  emit('cancel');
}

async function handleSubmit() {
  if (
    !props.open ||
    loading.value ||
    submitting.value ||
    permissionLoadFailed.value ||
    (props.mode === 'create' && !canCreateChild.value)
  ) {
    return;
  }

  const generation = formGeneration;
  const requestApi = api.value;
  const nodeId = props.mode === 'edit' ? props.nodeId : null;
  submitting.value = true;
  try {
    try {
      await formRef.value?.validate();
    } catch {
      return;
    }
    if (generation !== formGeneration) return;

    const selected = formData.value.permissionIds;
    const added = selected.filter((id) => !currentGrants.value.has(id));
    const hasGrantChanges =
      added.length > 0 || selected.length !== currentGrants.value.size;
    let permissionIds: number[] | undefined;
    if (
      props.canAssignPermissions &&
      !permissionEditorUnavailable.value &&
      (nodeId === null || hasGrantChanges)
    ) {
      if (currentParentId.value !== null) {
        const parentId = currentParentId.value;
        try {
          const parent = await requestApi.getNodeDetail(parentId);
          if (generation !== formGeneration) return;
          const allowedIds = requirePermissionIds(parent, parentId);
          parentPermissionIds.value = allowedIds;
          if (
            added.some(
              (id) =>
                !allowedIds.has(id) || !grantablePermissionIds.value.has(id),
            )
          ) {
            formData.value.permissionIds = selected.filter(
              (id) =>
                currentGrants.value.has(id) ||
                (allowedIds.has(id) && grantablePermissionIds.value.has(id)),
            );
            parentPermissionsChanged.value = true;
            return;
          }
        } catch {
          if (generation === formGeneration) {
            if (nodeId === null) permissionLoadFailed.value = true;
            else permissionEditorUnavailable.value = true;
          }
          return;
        }
      }
      permissionIds = [...selected, ...inactivePermissionIds.value];
    }
    const requestData = {
      name: formData.value.name,
      description: formData.value.description || undefined,
      type: formData.value.type,
      allow_members: formData.value.allowMembers,
      is_active: formData.value.isActive,
      sort_order: formData.value.sortOrder,
      parent_id: props.mode === 'create' ? props.parentId : undefined,
      ...(permissionIds === undefined ? {} : { permission_ids: permissionIds }),
      data_scope: formData.value.dataScope,
      custom_dept_ids:
        formData.value.dataScope === 'custom'
          ? formData.value.customDeptIds
          : undefined,
    };

    const result = await (nodeId === null
      ? requestApi.createNode(requestData)
      : requestApi.updateNode(nodeId, requestData));

    if (generation !== formGeneration) return;
    emit('success', {
      id: result.id,
      name: result.name,
      type: result.type || 'department',
    });
    emit('update:open', false);
  } finally {
    submitting.value = false;
  }
}

watch(
  () =>
    [
      props.open,
      props.apiPrefix,
      props.mode,
      props.nodeId,
      props.parentId,
      props.canAssignPermissions,
    ] as const,
  async ([open, apiPrefix, mode, nodeId, parentId, canAssignPermissions]) => {
    const generation = ++formGeneration;
    if (!open) return;

    const requestApi = api.value;
    loading.value = true;
    permissionLoadFailed.value = false;
    permissionEditorUnavailable.value = false;
    parentPermissionsChanged.value = false;
    deptTreeData.value = [];
    permissionCatalog.value = [];
    currentGrants.value = new Map();
    inactivePermissionIds.value = [];
    parentPermissionIds.value = new Set();
    currentParentId.value = parentId;
    resetForm();
    void loadDeptTree(generation);
    let editDetailLoaded = false;

    try {
      const detail =
        mode === 'edit' && nodeId !== null
          ? await requestApi.getNodeDetail(nodeId)
          : null;
      if (generation !== formGeneration) return;
      if (mode === 'edit' && (!detail || detail.id !== nodeId))
        throw new TypeError('Missing organization detail');

      const effectiveParentId = detail ? (detail.parentId ?? null) : parentId;
      currentParentId.value = effectiveParentId;
      if (detail) {
        const existingIds = canAssignPermissions
          ? [...requirePermissionIds(detail, detail.id)]
          : [];
        inactivePermissionIds.value = detail.inactivePermissionIds ?? [];
        currentGrants.value = new Map(
          (detail.permissionIds ?? []).map((id, index) => [
            id,
            detail.permissionCodes?.[index] ?? `#${id}`,
          ]),
        );
        formData.value = {
          name: detail.name,
          description: detail.description || '',
          type: detail.type || 'department',
          allowMembers: detail.allowMembers ?? true,
          isActive: detail.isActive,
          sortOrder: detail.sortOrder,
          permissionIds: existingIds,
          dataScope: detail.dataScope || 'self',
          customDeptIds: detail.customDeptIds || [],
        };
        editDetailLoaded = true;
      } else if (props.initialData) {
        formData.value = {
          ...formData.value,
          ...props.initialData,
        };
      }

      if (!canAssignPermissions) return;
      const [catalog, parent] = await Promise.all([
        apiPrefix === 'tenant'
          ? getTenantPermissionTreeApi()
          : getPermissionTreeApi(),
        effectiveParentId === null
          ? null
          : requestApi.getNodeDetail(effectiveParentId),
      ]);
      if (generation !== formGeneration) return;
      if (effectiveParentId !== null) {
        parentPermissionIds.value = requirePermissionIds(
          parent,
          effectiveParentId,
        );
      }
      permissionCatalog.value = catalog;
      if (mode === 'create') {
        formData.value.permissionIds = (
          props.initialData?.permissionIds ?? []
        ).filter((id) => grantablePermissionIds.value.has(id));
      }
    } catch {
      if (generation === formGeneration) {
        permissionLoadFailed.value = !editDetailLoaded;
        permissionEditorUnavailable.value = editDetailLoaded;
      }
    } finally {
      if (generation === formGeneration) loading.value = false;
    }
  },
  { immediate: true },
);
</script>

<template>
  <Modal
    :open="open"
    :title="dialogTitle"
    :width="680"
    :confirm-loading="submitting"
    :ok-button-props="{
      disabled: loading || submitting || permissionLoadFailed,
    }"
    :mask-closable="false"
    :ok-text="$t('shared.orgNode.save')"
    :cancel-text="$t('shared.orgNode.cancel')"
    @cancel="handleClose"
    @ok="handleSubmit"
  >
    <Alert
      v-if="mode === 'create' && !canCreateChild"
      :message="$t('shared.orgNode.cannotCreateChild')"
      :description="$t('shared.orgNode.cannotCreateChildDesc')"
      type="warning"
      show-icon
      class="mb-4"
    />

    <Alert
      :message="$t('shared.orgNode.scopeHintTitle')"
      :description="$t('shared.orgNode.scopeHintDescription')"
      type="info"
      show-icon
      class="mb-4"
    />
    <Alert
      v-if="permissionLoadFailed"
      :message="$t('shared.orgNode.parentPermissionLoadFailed')"
      type="error"
      show-icon
      class="mb-4"
    />
    <Alert
      v-else-if="permissionEditorUnavailable"
      :message="$t('shared.orgNode.editPermissionScopeUnavailable')"
      type="warning"
      show-icon
      class="mb-4"
    />
    <Alert
      v-else-if="parentPermissionsChanged"
      :message="$t('shared.orgNode.parentPermissionsChanged')"
      type="warning"
      show-icon
      class="mb-4"
    />

    <Spin :spinning="loading">
      <Form
        ref="formRef"
        :model="formData"
        :rules="formRulesWithScope"
        layout="vertical"
        :disabled="
          loading || submitting || (mode === 'create' && !canCreateChild)
        "
      >
        <FormItem :label="$t('shared.orgNode.nodeType')" name="type" required>
          <RadioGroup
            v-model:value="formData.type"
            :disabled="mode === 'edit'"
            @change="
              (event: RadioChangeEvent) =>
                handleTypeChange(event.target.value as OrgNodeType)
            "
          >
            <div class="grid grid-cols-3 gap-3">
              <div
                v-for="option in typeOptions"
                :key="option.value"
                class="relative"
              >
                <Radio
                  :value="option.value"
                  :disabled="option.disabled"
                  class="!absolute !opacity-0"
                />
                <div
                  class="cursor-pointer rounded-lg border-2 p-3 transition-all"
                  :class="[
                    formData.type === option.value
                      ? 'border-primary bg-primary/5'
                      : 'border-gray-200 hover:border-gray-300 dark:border-gray-700',
                    option.disabled ? 'cursor-not-allowed opacity-50' : '',
                  ]"
                  @click="
                    !option.disabled &&
                    mode !== 'edit' &&
                    ((formData.type = option.value),
                    handleTypeChange(option.value))
                  "
                >
                  <div class="flex items-center gap-2">
                    <IconifyIcon :icon="option.icon" class="h-5 w-5" />
                    <span class="font-medium">{{ option.label }}</span>
                  </div>
                  <div class="mt-1 text-xs text-gray-500">
                    {{ option.description }}
                  </div>
                </div>
              </div>
            </div>
          </RadioGroup>
        </FormItem>

        <FormItem :label="$t('shared.orgNode.name')" name="name" required>
          <Input
            v-model:value="formData.name"
            :placeholder="$t('shared.orgNode.namePlaceholder')"
            :maxlength="50"
            show-count
          />
        </FormItem>

        <FormItem :label="$t('shared.orgNode.description')" name="description">
          <Textarea
            v-model:value="formData.description"
            :placeholder="$t('shared.orgNode.descriptionPlaceholder')"
            :rows="3"
            :maxlength="200"
            show-count
          />
        </FormItem>

        <div class="grid grid-cols-3 gap-4">
          <FormItem
            :label="$t('shared.orgNode.allowMembers')"
            name="allowMembers"
          >
            <Switch v-model:checked="formData.allowMembers" />
          </FormItem>
          <FormItem :label="$t('shared.orgNode.isActive')" name="isActive">
            <Switch v-model:checked="formData.isActive" />
          </FormItem>
          <FormItem :label="$t('shared.orgNode.sortOrder')" name="sortOrder">
            <InputNumber
              v-model:value="formData.sortOrder"
              :min="0"
              :max="9999"
              class="!w-full"
            />
          </FormItem>
        </div>

        <div
          v-if="
            props.canAssignPermissions &&
            !permissionLoadFailed &&
            !permissionEditorUnavailable
          "
          class="rounded-lg border border-border/60 p-4"
        >
          <div class="mb-3">
            <div class="text-sm font-medium text-foreground">
              {{ $t('shared.orgNode.permissions') }}
            </div>
            <div class="mt-1 text-xs text-muted-foreground">
              {{
                $t('shared.orgNode.selectedCount', {
                  count: formData.permissionIds.length,
                })
              }}
            </div>
            <p
              v-if="hasPreviousParentGrants"
              class="mt-1 text-xs text-muted-foreground"
            >
              {{ $t('shared.orgNode.previousParentGrants') }}
            </p>
          </div>
          <PermissionSelector
            v-model="treeSelection"
            :permissions="permissionCatalog"
            :disabled-permission-ids="unavailablePermissionIds"
            :check-strictly="
              currentParentId !== null || unavailablePermissionIds.length > 0
            "
            :loading="loading || submitting"
            :show-inherited-badge="false"
          />
          <div v-if="grantsOutsideCatalog.length > 0" class="mt-3">
            <p class="text-xs text-muted-foreground">
              {{ $t('shared.orgNode.existingGrantsOutsideCatalog') }}
            </p>
            <div class="flex flex-wrap gap-2">
              <Checkbox
                v-for="[id, label] in grantsOutsideCatalog"
                :key="id"
                :checked="formData.permissionIds.includes(id)"
                @change="
                  ({ target }) => toggleExistingGrant(id, target.checked)
                "
              >
                {{ label }}
              </Checkbox>
            </div>
          </div>
        </div>

        <div class="rounded-lg border border-border/60 p-4">
          <div class="mb-3">
            <div class="text-sm font-medium text-foreground">
              {{ $t('shared.orgNode.leaderScope') }}
            </div>
            <div class="mt-1 text-xs text-muted-foreground">
              {{ $t('shared.orgNode.leaderScopeDescription') }}
            </div>
          </div>

          <FormItem :label="$t('shared.orgNode.leaderScope')" name="dataScope">
            <Select
              v-model:value="formData.dataScope"
              :placeholder="$t('shared.orgNode.selectLeaderScope')"
              class="!w-full"
            >
              <SelectOption
                v-for="option in leaderScopeOptions"
                :key="option.value"
                :value="option.value"
              >
                <div>
                  <span>{{ option.label }}</span>
                  <span class="ml-2 text-xs text-muted-foreground">
                    {{ option.description }}
                  </span>
                </div>
              </SelectOption>
            </Select>
          </FormItem>

          <FormItem
            v-if="showCustomDeptSelector"
            :label="$t('shared.orgNode.customScopeNodes')"
            name="customDeptIds"
          >
            <TreeSelect
              v-model:value="formData.customDeptIds"
              :tree-data="deptTreeData"
              :loading="deptTreeLoading"
              tree-checkable
              multiple
              allow-clear
              show-checked-strategy="SHOW_CHILD"
              :placeholder="$t('shared.orgNode.selectCustomScopeNodes')"
              class="!w-full"
            />
          </FormItem>
        </div>
      </Form>
    </Spin>
  </Modal>
</template>
