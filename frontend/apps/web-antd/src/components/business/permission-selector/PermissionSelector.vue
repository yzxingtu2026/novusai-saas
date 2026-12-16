<script lang="ts" setup>
/**
 * PermissionSelector Component
 * 权限选择器组件
 *
 * Supports displaying inherited vs own permissions.
 * 支持显示继承权限和自有权限区分。
 * Reusable for both admin and tenant sides.
 * 可复用于 admin 和 tenant 两端。
 */
import type { TreeProps as AntTreeProps } from 'ant-design-vue';
import type { Key } from 'ant-design-vue/es/_util/type';

import type { AntTreeNode, PermissionNode } from './types';

import { computed, onBeforeUnmount, ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

import {
  Button,
  Checkbox,
  Empty,
  Input,
  Spin,
  Tag,
  Tooltip,
  Tree,
} from 'ant-design-vue';

import { $t } from '#/locales';

import { getMenuGrantedOperationIds } from './plan-selection';
import {
  getAllPermissionIds,
  getExpandedKeys,
  transformToAntTreeData,
} from './types';

// Props / 属性
const props = withDefaults(
  defineProps<{
    /** Enable independent selection of menu and operation IDs. */
    checkStrictly?: boolean;
    /** Default expanded level / 默认展开层级 */
    defaultExpandedLevel?: number;
    /** Visible entries that cannot be added. Existing grants should be omitted. */
    disabledPermissionIds?: number[];
    /** Inherited permission source mapping Map<permissionId, roleName> / 继承权限的来源映射 */
    inheritedFromMap?: Map<number, string>;
    /** Inherited permission ID list (shown as grey locked) / 继承的权限 ID 列表 */
    inheritedPermissionIds?: number[];
    /** Enable the tenant-plan menu-to-operation grant contract. */
    inheritMenuOperations?: boolean;
    /** Loading state / 加载状态 */
    loading?: boolean;
    /** Selected permission ID list (v-model) / 选中的权限 ID 列表 */
    modelValue?: number[];
    /** Permission tree data / 权限树数据 */
    permissions: PermissionNode[];
    /** Whether to show inherited badge / 是否显示继承标识 */
    showInheritedBadge?: boolean;
    /** Whether to show select all/deselect buttons / 是否显示全选/取消按钮 */
    showSelectAll?: boolean;
  }>(),
  {
    checkStrictly: false,
    modelValue: () => [],
    inheritedPermissionIds: () => [],
    inheritMenuOperations: false,
    inheritedFromMap: () => new Map(),
    loading: false,
    showInheritedBadge: true,
    defaultExpandedLevel: 0,
    disabledPermissionIds: () => [],
    showSelectAll: true,
  },
);

// Emits / 事件
const emit = defineEmits<{
  change: [value: number[]];
  'update:modelValue': [value: number[]];
}>();

// Internal state / 内部状态
const expandedKeys = ref<Key[]>([]);
const checkedKeys = ref<number[]>([]);
const searchText = ref('');
const treeAnimationTimers = ref<ReturnType<typeof setTimeout>[]>([]);
const BRANCH_SWITCH_TRANSITION_MS = 150;

// Key relations / 节点关系
const parentKeyMap = computed(() => {
  const map = new Map<number, null | number>();

  function walk(nodes: PermissionNode[], parentId: null | number = null) {
    for (const node of nodes) {
      map.set(node.id, parentId);
      if (node.children && node.children.length > 0) {
        walk(node.children, node.id);
      }
    }
  }

  walk(props.permissions);
  return map;
});

const descendantKeyMap = computed(() => {
  const map = new Map<number, number[]>();

  function collect(node: PermissionNode): number[] {
    const descendants: number[] = [];
    for (const child of node.children || []) {
      descendants.push(child.id, ...collect(child));
    }
    map.set(node.id, descendants);
    return descendants;
  }

  for (const node of props.permissions) {
    collect(node);
  }

  return map;
});

// Computed: inherited permission ID set / 继承权限 ID 集合
const inheritedIdSet = computed(() => new Set(props.inheritedPermissionIds));
const explicitIds = computed(() => new Set(checkedKeys.value));
const menuGrantedIds = computed(() => {
  if (!props.inheritMenuOperations) return new Set<number>();
  const granted = getMenuGrantedOperationIds(
    props.permissions,
    explicitIds.value,
  );
  return new Set([...granted].filter((id) => !explicitIds.value.has(id)));
});
const displayInheritedIds = computed(
  () => new Set([...inheritedIdSet.value, ...menuGrantedIds.value]),
);
const disabledIdSet = computed(() => new Set(props.disabledPermissionIds));
const shownPermissions = computed(() => {
  const query = searchText.value.trim().toLocaleLowerCase();
  if (!query) return props.permissions;
  function filter(nodes: PermissionNode[]): PermissionNode[] {
    return nodes.flatMap((node) => {
      if (
        node.name.toLocaleLowerCase().includes(query) ||
        node.code.toLocaleLowerCase().includes(query)
      )
        return [node];
      const children = filter(node.children ?? []);
      return children.length > 0 ? [{ ...node, children }] : [];
    });
  }
  return filter(props.permissions);
});

// Computed: tree data / 树形数据
const treeData = computed(() =>
  transformToAntTreeData(
    shownPermissions.value,
    displayInheritedIds.value,
    props.inheritedFromMap,
    menuGrantedIds.value,
    disabledIdSet.value,
  ),
);

// Computed: all permission IDs / 所有权限 ID
const allPermissionIds = computed(() => getAllPermissionIds(props.permissions));

// Computed: selectable permission IDs (excluding inherited) / 可选权限 ID
const selectableIds = computed(() =>
  allPermissionIds.value.filter(
    (id) => !inheritedIdSet.value.has(id) && !disabledIdSet.value.has(id),
  ),
);

const totalCount = computed(
  () =>
    allPermissionIds.value.filter((id) => !disabledIdSet.value.has(id)).length,
);
const displayedCheckedKeys = computed(() =>
  allPermissionIds.value.filter(
    (id) =>
      !disabledIdSet.value.has(id) &&
      (explicitIds.value.has(id) || displayInheritedIds.value.has(id)),
  ),
);
const selectedPermissionKeySet = computed(
  () => new Set(displayedCheckedKeys.value),
);
const selectedCount = computed(() => selectedPermissionKeySet.value.size);
const isAllSelected = computed(
  () => totalCount.value > 0 && selectedCount.value === totalCount.value,
);
const isIndeterminate = computed(
  () => selectedCount.value > 0 && !isAllSelected.value,
);
const expandedKeySet = computed(
  () =>
    new Set(
      expandedKeys.value.filter(
        (key): key is number => typeof key === 'number',
      ),
    ),
);

function isPartialBranch(id: number): boolean {
  if (!props.inheritMenuOperations) return false;
  const granted = selectedPermissionKeySet.value;
  const descendants = descendantKeyMap.value.get(id) ?? [];
  const selected =
    descendants.filter((childId) => granted.has(childId)).length +
    Number(granted.has(id));
  return selected > 0 && selected < descendants.length + 1;
}

// Watch props.modelValue changes (deep watch to ensure array updates) / 监听 props.modelValue 变化
watch(
  () => props.modelValue,
  (newVal) => {
    // Only update when value truly changes, avoid infinite loop / 只有当值真正变化时才更新
    const newKeys = [...newVal];
    if (JSON.stringify(checkedKeys.value) !== JSON.stringify(newKeys)) {
      checkedKeys.value = newKeys;
    }
  },
  { immediate: true, deep: true },
);

// Watch permission data changes, initialize expanded state / 监听权限数据变化，初始化展开状态
watch(
  () => [props.defaultExpandedLevel, props.permissions],
  () => {
    searchText.value = '';
    expandedKeys.value =
      props.permissions.length > 0 && props.defaultExpandedLevel > 0
        ? getExpandedKeys(props.permissions, props.defaultExpandedLevel)
        : [];
  },
  { immediate: true },
);

function getBranchKeys(targetKey: Key): Key[] {
  if (typeof targetKey !== 'number') {
    return [];
  }

  const branch: number[] = [];
  let current: null | number = targetKey;

  while (typeof current === 'number') {
    branch.push(current);
    current = parentKeyMap.value.get(current) ?? null;
  }

  return branch.toReversed();
}

function clearTreeAnimationTimers() {
  treeAnimationTimers.value.forEach((timer) => clearTimeout(timer));
  treeAnimationTimers.value = [];
}

function queueTreeAnimation(callback: () => void, delay: number) {
  const timer = setTimeout(() => {
    callback();
    treeAnimationTimers.value = treeAnimationTimers.value.filter(
      (currentTimer) => currentTimer !== timer,
    );
  }, delay);

  treeAnimationTimers.value = [...treeAnimationTimers.value, timer];
}

function isNodeExpanded(nodeKey: Key) {
  return typeof nodeKey === 'number' && expandedKeySet.value.has(nodeKey);
}

function resolvePermissionIcon(nodeData: AntTreeNode) {
  if (nodeData.icon) {
    return nodeData.icon;
  }

  if (nodeData.type === 'menu') {
    return 'lucide:layout-grid';
  }

  if (nodeData.type === 'button' || nodeData.type === 'operation') {
    return 'lucide:mouse-pointer-click';
  }

  return 'lucide:plug';
}

/**
 * Keep only one expanded branch / 仅保留一个展开分支
 */
const handleExpand: NonNullable<AntTreeProps['onExpand']> = (
  nextExpandedKeys,
  info,
) => {
  clearTreeAnimationTimers();

  const nodeKey = info.node.key;

  if (typeof nodeKey !== 'number') {
    expandedKeys.value = [...nextExpandedKeys];
    return;
  }

  if (info.expanded) {
    const targetBranchKeys = getBranchKeys(nodeKey);
    const currentExpandedKeys = expandedKeys.value.filter(
      (key): key is number => typeof key === 'number',
    );
    const sharedKeys = currentExpandedKeys.filter((key) =>
      targetBranchKeys.includes(key),
    );

    if (sharedKeys.length === currentExpandedKeys.length) {
      expandedKeys.value = targetBranchKeys;
      return;
    }

    expandedKeys.value = sharedKeys;
    queueTreeAnimation(() => {
      expandedKeys.value = targetBranchKeys;
    }, BRANCH_SWITCH_TRANSITION_MS);
    return;
  }

  const removedKeys = new Set<number>([
    nodeKey,
    ...(descendantKeyMap.value.get(nodeKey) || []),
  ]);
  expandedKeys.value = expandedKeys.value.filter(
    (key) => typeof key !== 'number' || !removedKeys.has(key),
  );
};

onBeforeUnmount(() => {
  clearTreeAnimationTimers();
});

/**
 * Handle check change / 处理选中变化
 */
function handleCheck(
  checked: Key[] | { checked: Key[]; halfChecked: Key[] },
  _info: unknown,
) {
  // Handle strict and non-strict mode / 处理严格模式和非严格模式
  const keys = Array.isArray(checked) ? checked : checked.checked;
  // Filter numeric keys and exclude inherited permissions / 过滤出数字类型的 key，并排除继承权限
  const numericKeys = keys
    .filter((key): key is number => typeof key === 'number')
    .filter(
      (id) =>
        !displayInheritedIds.value.has(id) && !disabledIdSet.value.has(id),
    );

  // Ant Tree reports only displayed keys while searching. Preserve other grants.
  const shownIds = new Set(getAllPermissionIds(shownPermissions.value));
  numericKeys.push(...checkedKeys.value.filter((id) => !shownIds.has(id)));

  const nextKeys = [...new Set(numericKeys)];
  checkedKeys.value = nextKeys;
  emit('update:modelValue', nextKeys);
  emit('change', nextKeys);
}

/**
 * Select all / 全选
 */
function selectAll() {
  const newKeys = new Set([...checkedKeys.value, ...selectableIds.value]);
  if (props.inheritMenuOperations) {
    for (const id of getMenuGrantedOperationIds(props.permissions, newKeys)) {
      if (!explicitIds.value.has(id)) newKeys.delete(id);
    }
  }
  checkedKeys.value = [...newKeys];
  emit('update:modelValue', checkedKeys.value);
  emit('change', checkedKeys.value);
}

/**
 * Deselect all / 取消全选
 */
function deselectAll() {
  // Keep only inherited permissions / 只保留继承的权限
  const newKeys = checkedKeys.value.filter((id) =>
    inheritedIdSet.value.has(id),
  );
  checkedKeys.value = newKeys;
  emit('update:modelValue', newKeys);
  emit('change', newKeys);
}

/**
 * Toggle select all state / 切换全选状态
 */
function toggleSelectAll() {
  if (isAllSelected.value) {
    deselectAll();
  } else {
    selectAll();
  }
}

/**
 * Get node keys grouped by level / 获取按层级分组的节点 key
 */
function getKeysByLevel(nodes: AntTreeNode[], level = 0): Map<number, Key[]> {
  const levelMap = new Map<number, Key[]>();

  function traverse(nodeList: AntTreeNode[], currentLevel: number) {
    for (const node of nodeList) {
      if (!levelMap.has(currentLevel)) {
        levelMap.set(currentLevel, []);
      }
      levelMap.get(currentLevel)!.push(node.key);
      if (node.children && node.children.length > 0) {
        traverse(node.children, currentLevel + 1);
      }
    }
  }

  traverse(nodes, level);
  return levelMap;
}

/**
 * Expand all nodes (smooth transition) / 展开所有节点
 */
function expandAll() {
  clearTreeAnimationTimers();
  const levelMap = getKeysByLevel(treeData.value);
  const levels = [...levelMap.keys()].toSorted((a, b) => a - b);

  // Expand layer by layer, 80ms interval / 逐层展开
  let currentKeys: Key[] = [];
  levels.forEach((level, index) => {
    queueTreeAnimation(() => {
      currentKeys = [...currentKeys, ...(levelMap.get(level) || [])];
      expandedKeys.value = [...currentKeys];
    }, index * 80);
  });
}

/**
 * Collapse all nodes (smooth transition) / 折叠所有节点
 */
function collapseAll() {
  clearTreeAnimationTimers();
  const levelMap = getKeysByLevel(treeData.value);
  const levels = [...levelMap.keys()].toSorted((a, b) => b - a); // Start collapsing from deepest level / 从最深层开始折叠

  // Collapse layer by layer, 60ms interval / 逐层折叠
  let currentKeys = [...expandedKeys.value];
  levels.forEach((level, index) => {
    queueTreeAnimation(() => {
      const keysToRemove = new Set(levelMap.get(level) || []);
      currentKeys = currentKeys.filter((k) => !keysToRemove.has(k));
      expandedKeys.value = [...currentKeys];
    }, index * 60);
  });
}

// Expose methods / 暴露方法
defineExpose({
  expandAll,
  collapseAll,
  selectAll,
  deselectAll,
});
</script>

<template>
  <div class="permission-selector">
    <Spin :spinning="loading">
      <!-- Toolbar / 工具栏 -->
      <div
        v-if="showSelectAll && permissions.length > 0"
        class="mb-2 flex items-center justify-between"
      >
        <div class="flex items-center gap-3">
          <Checkbox
            :checked="isAllSelected"
            :disabled="selectableIds.length === 0"
            :indeterminate="isIndeterminate"
            @change="toggleSelectAll"
          >
            {{
              isAllSelected
                ? $t('shared.common.deselectAll')
                : $t('shared.common.selectAll')
            }}
          </Checkbox>
          <span class="text-xs text-muted-foreground">
            {{
              $t('component.permissionSelector.selectedSummary', {
                selected: selectedCount,
                total: totalCount,
              })
            }}
          </span>
        </div>
        <div class="flex gap-2">
          <Button size="small" type="text" @click="expandAll">
            <IconifyIcon icon="lucide:unfold-vertical" class="mr-1" />
            {{ $t('shared.common.expandAll') }}
          </Button>
          <Button size="small" type="text" @click="collapseAll">
            <IconifyIcon icon="lucide:fold-vertical" class="mr-1" />
            {{ $t('shared.common.collapseAll') }}
          </Button>
        </div>
      </div>

      <Input
        v-if="permissions.length > 0"
        v-model:value="searchText"
        :placeholder="$t('component.permissionSelector.searchPlaceholder')"
        allow-clear
        class="mb-2"
      />

      <Empty
        v-if="!loading && permissions.length === 0"
        :description="$t('shared.common.noData')"
      />

      <Tree
        v-else
        :key="searchText.trim()"
        class="permission-tree"
        :expanded-keys="
          searchText.trim()
            ? getAllPermissionIds(shownPermissions)
            : expandedKeys
        "
        :checked-keys="displayedCheckedKeys"
        :tree-data="treeData as AntTreeProps['treeData']"
        checkable
        :selectable="false"
        :block-node="true"
        :check-strictly="checkStrictly || inheritMenuOperations"
        @check="handleCheck"
        @expand="handleExpand"
      >
        <template #switcherIcon="switcherProps">
          <span
            class="permission-switcher"
            :class="{
              'is-expanded': switcherProps.expanded,
              'is-leaf': switcherProps.isLeaf,
            }"
          >
            <IconifyIcon
              v-if="!switcherProps.isLeaf"
              icon="lucide:chevron-right"
              class="permission-switcher__icon"
            />
          </span>
        </template>
        <template #title="nodeData">
          <div
            class="permission-node"
            :class="{
              'is-expanded': isNodeExpanded(nodeData.key),
              'is-inherited': nodeData.isInherited,
              'is-selected': selectedPermissionKeySet.has(nodeData.key),
            }"
          >
            <div class="permission-node__main">
              <!-- Permission icon: prefer custom icon, fallback to type-based default / 权限图标 -->
              <IconifyIcon
                :icon="resolvePermissionIcon(nodeData)"
                class="permission-node__type-icon size-4 flex-shrink-0"
                :class="{
                  'text-primary': nodeData.type === 'menu',
                  'text-success':
                    nodeData.type === 'button' || nodeData.type === 'operation',
                  'text-warning': nodeData.type === 'api',
                  'opacity-50': nodeData.isInherited,
                }"
              />

              <!-- Permission name / 权限名称 -->
              <span
                class="permission-node__title"
                :class="{
                  'text-muted-foreground': nodeData.isInherited,
                }"
              >
                {{ nodeData.title }}
              </span>

              <!-- Permission code / 权限代码 -->
              <span
                class="permission-node__code font-mono text-xs"
                :class="{
                  'text-muted-foreground/50': nodeData.isInherited,
                  'text-muted-foreground': !nodeData.isInherited,
                }"
              >
                {{ nodeData.code }}
              </span>
            </div>

            <!-- Inherited badge / 继承标识 -->
            <Tooltip
              v-if="showInheritedBadge && nodeData.isInherited"
              :title="
                nodeData.isMenuGranted
                  ? $t('component.permissionSelector.grantedByMenu')
                  : nodeData.inheritedFrom
                    ? $t('component.permissionSelector.inheritedFrom', {
                        role: nodeData.inheritedFrom,
                      })
                    : $t('component.permissionSelector.inherited')
              "
            >
              <Tag color="default" class="permission-node__badge !m-0 text-xs">
                <IconifyIcon icon="lucide:link" class="mr-1 size-3" />
                {{
                  nodeData.isMenuGranted
                    ? $t('component.permissionSelector.grantedByMenu')
                    : $t('component.permissionSelector.inherited')
                }}
              </Tag>
            </Tooltip>
            <Tag
              v-if="nodeData.isUnavailable"
              class="permission-node__badge !m-0 text-xs"
            >
              {{
                $t(
                  nodeData.raw.assignable === false
                    ? 'component.permissionSelector.operatorNotGranted'
                    : 'component.permissionSelector.parentNotGranted',
                )
              }}
            </Tag>
            <Tag
              v-if="isPartialBranch(nodeData.key)"
              class="permission-node__badge !m-0 text-xs"
            >
              {{ $t('component.permissionSelector.partialBranch') }}
            </Tag>
          </div>
        </template>
      </Tree>
    </Spin>
  </div>
</template>

<style lang="scss" scoped>
.permission-selector {
  :deep(.permission-tree.ant-tree) {
    background: transparent;

    .ant-tree-treenode {
      align-items: center;
      width: 100%;
      padding: 1px 0;
      transition: transform 0.25s ease;
    }

    .ant-tree-node-content-wrapper {
      flex: 1;
      min-width: 0;
      padding: 0 !important;
      background: transparent !important;

      &:hover {
        background-color: transparent;
      }
    }

    .ant-tree-indent-unit {
      width: 16px;
    }

    .ant-tree-switcher {
      display: inline-flex;
      align-items: center;
      align-self: center;
      justify-content: center;
      width: 18px;
      min-width: 18px;
      height: 18px;
      margin-inline-end: 6px;
      color: hsl(var(--muted-foreground));
      border-radius: 999px;
      transition:
        background-color 0.25s ease,
        color 0.25s ease,
        transform 0.25s ease;
    }

    .ant-tree-switcher-noop {
      visibility: hidden;
    }

    .ant-tree-checkbox {
      align-self: center;
      margin-inline-end: 6px;
    }

    .ant-tree-checkbox-inner {
      width: 16px;
      height: 16px;
      border-radius: 6px;
      transition:
        background-color 0.25s ease,
        border-color 0.25s ease,
        box-shadow 0.25s ease;
    }

    .ant-tree-checkbox-checked .ant-tree-checkbox-inner,
    .ant-tree-checkbox-indeterminate .ant-tree-checkbox-inner {
      background-color: hsl(var(--primary));
      border-color: hsl(var(--primary));
      box-shadow: 0 0 0 4px hsl(var(--primary) / 12%);
    }

    .ant-tree-checkbox-disabled {
      .ant-tree-checkbox-inner {
        background-color: hsl(var(--muted));
        border-color: hsl(var(--border));
      }

      &.ant-tree-checkbox-checked .ant-tree-checkbox-inner {
        background-color: hsl(var(--muted));
        border-color: hsl(var(--border));

        &::after {
          border-color: hsl(var(--muted-foreground));
        }
      }
    }

    .ant-tree-treenode:hover > .ant-tree-switcher {
      color: hsl(var(--foreground));
    }

    .ant-tree-treenode:hover
      .permission-node:not(.is-selected):not(.is-inherited) {
      background-color: hsl(var(--accent));
      border-color: hsl(var(--border) / 70%);
    }
  }
}

.permission-switcher {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  line-height: 1;

  &.is-leaf {
    pointer-events: none;
    opacity: 0;
  }

  &.is-expanded {
    .permission-switcher__icon {
      transform: translateY(1px) rotate(90deg);
    }
  }
}

.permission-switcher__icon {
  display: block;
  font-size: 12px;
  line-height: 1;
  opacity: 0.78;
  transform: translateY(1px);
  transition: transform 0.25s ease;
}

.permission-node {
  display: flex;
  gap: 10px;
  align-items: center;
  min-height: 36px;
  padding: 5px 10px;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 12px;
  transition:
    background-color 0.25s ease,
    border-color 0.25s ease,
    box-shadow 0.25s ease;

  &.is-selected {
    background-color: hsl(var(--primary) / 12%);
    border-color: hsl(var(--primary) / 45%);
  }

  &.is-expanded {
    border-inline-start: 3px solid hsl(var(--muted-foreground) / 55%);

    .permission-node__type-icon {
      transform: scale(1.06);
    }
  }

  &.is-inherited {
    background-color: hsl(var(--muted) / 55%);
    border-color: hsl(var(--border) / 70%);
  }
}

.permission-node__main {
  display: flex;
  flex: 1;
  gap: 8px;
  align-items: center;
  min-width: 0;
}

.permission-node__type-icon {
  transition:
    transform 0.25s ease,
    opacity 0.25s ease;
}

.permission-node__title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  transition: color 0.25s ease;
}

.permission-node__code {
  min-width: 0;
  max-width: min(48%, 360px);
  margin-left: auto;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 11px;
  white-space: nowrap;
  transition: color 0.25s ease;
}

.permission-node__badge {
  flex-shrink: 0;
}
</style>
