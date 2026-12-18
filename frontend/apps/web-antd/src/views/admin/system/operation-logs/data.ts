/**
 * 操作日志管理 - 表格列和搜索配置
 */
import type { VbenFormSchema } from '#/adapter/form';
import type { OnActionClickFn, VxeTableGridOptions } from '#/adapter/vxe-table';
import type { adminApi } from '#/api';

import {
  identityRemoteSelect,
  searchDateRange,
  searchInput,
} from '#/adapter/form';
import { checkboxColumn } from '#/adapter/vxe-table';
import { getOperatorsSelectApi } from '#/api/admin/operation-log';
import { $t } from '#/locales';

import { createAdminIdentityModel } from '../../_shared/identity';

type OperationLogInfo = adminApi.OperationLogInfo;

const STATUS_CODE_OPTIONS = [
  200, 400, 401, 403, 404, 405, 409, 422, 429, 500, 502, 503,
].map((code) => ({
  label: `${code}`,
  value: code,
}));

/**
 * 获取响应状态颜色
 */
export function getStatusColor(status: number | undefined): string {
  if (status === undefined || status === null) return 'default';
  if (status >= 200 && status < 300) return 'success';
  if (status >= 400 && status < 500) return 'warning';
  if (status >= 500) return 'error';
  return 'default';
}

/**
 * 获取请求方法颜色
 */
export function getMethodColor(method: string | undefined): string {
  if (!method) return 'default';
  switch (method.toUpperCase()) {
    case 'DELETE': {
      return 'red';
    }
    case 'GET': {
      return 'blue';
    }
    case 'PATCH': {
      return 'purple';
    }
    case 'POST': {
      return 'green';
    }
    case 'PUT': {
      return 'orange';
    }
    default: {
      return 'default';
    }
  }
}

interface OperationLogIdentityInput {
  avatar?: null | string;
  displayName?: null | string;
  id: null | number | string | undefined;
  isActive?: boolean;
  isLeader?: boolean;
  isOwner?: boolean;
  nickname?: null | string;
  orgNodeName?: null | string;
  roleName?: null | string;
  userType?: null | string;
  username?: null | string;
}

export function createOperationLogIdentityModel(
  identity: OperationLogIdentityInput,
) {
  return createAdminIdentityModel({
    avatar: identity.avatar,
    displayName: identity.displayName,
    id: identity.id ?? identity.username ?? 'operation-log-user',
    includeTypeBadge: true,
    isActive: identity.isActive,
    isLeader: identity.isLeader,
    isOwner: identity.isOwner,
    nickname: identity.nickname,
    orgNodeName: identity.orgNodeName,
    roleName: identity.roleName,
    userType: identity.userType,
    username:
      identity.displayName || identity.nickname ? undefined : identity.username,
  });
}

/**
 * 表格列定义
 */
export function useColumns<T = OperationLogInfo>(
  onActionClick: OnActionClickFn<T>,
): VxeTableGridOptions['columns'] {
  return [
    checkboxColumn,
    {
      field: 'username',
      title: $t('admin.system.operationLog.username'),
      width: 220,
      slots: {
        default: 'username_cell',
      },
    },
    {
      field: 'module',
      title: $t('admin.system.operationLog.module'),
      minWidth: 140,
      slots: {
        default: 'module_cell',
      },
    },
    {
      field: 'action',
      title: $t('admin.system.operationLog.action'),
      minWidth: 160,
      slots: {
        default: 'action_cell',
      },
    },
    {
      field: 'method',
      title: $t('admin.system.operationLog.method'),
      width: 100,
      align: 'center',
      slots: {
        default: 'method_cell',
      },
    },
    {
      field: 'path',
      title: $t('admin.system.operationLog.path'),
      minWidth: 200,
      slots: {
        default: 'path_cell',
      },
    },
    {
      field: 'statusCode',
      title: $t('admin.system.operationLog.statusCode'),
      width: 100,
      align: 'center',
      slots: {
        default: 'statusCode_cell',
      },
    },
    {
      field: 'durationMs',
      title: $t('admin.system.operationLog.durationMs'),
      width: 100,
      align: 'center',
      slots: {
        default: 'durationMs_cell',
      },
    },
    {
      field: 'ip',
      title: $t('admin.system.operationLog.ip'),
      width: 140,
      slots: {
        default: 'ip_cell',
      },
    },
    {
      field: 'createdAt',
      title: $t('admin.system.operationLog.createdAt'),
      width: 160,
      slots: {
        default: 'createdAt_cell',
      },
    },
    {
      align: 'center',
      cellRender: {
        attrs: {
          resource: 'operation_log',
          nameField: 'id',
          nameTitle: 'ID',
          onClick: onActionClick,
        },
        name: 'CellOperation',
        options: [
          {
            code: 'detail',
            text: $t('admin.system.operationLog.detail'),
            icon: 'lucide:eye',
            accessCodes: ['operation_log:detail'],
          },
          'delete',
        ],
      },
      field: 'operation',
      fixed: 'right',
      title: $t('admin.common.operation'),
      width: 140,
    },
  ];
}

/**
 * 搜索表单 Schema
 */
export function useGridFormSchema(): VbenFormSchema[] {
  return [
    identityRemoteSelect({
      api: getOperatorsSelectApi,
      displayField: 'display_name',
      displayFallbackFields: ['nickname', 'label', 'username'],
      fieldName: 'filter[username]',
      label: $t('admin.system.operationLog.username'),
      placeholder: $t('admin.system.operationLog.placeholder.searchUsername'),
      pageSize: 10,
      componentProps: {
        showSecondaryText: false,
      },
    }),
    searchInput('trace_id', $t('admin.system.operationLog.traceId'), {
      op: 'eq',
      placeholder: $t('admin.system.operationLog.placeholder.searchTraceId'),
    }),
    searchInput('module', $t('admin.system.operationLog.module'), {
      placeholder: $t('admin.system.operationLog.placeholder.searchModule'),
    }),
    searchInput('action', $t('admin.system.operationLog.action'), {
      placeholder: $t('admin.system.operationLog.placeholder.searchAction'),
    }),
    {
      component: 'Select',
      componentProps: {
        allowClear: true,
        class: 'w-full',
        options: STATUS_CODE_OPTIONS,
        placeholder: $t(
          'admin.system.operationLog.placeholder.searchStatusCode',
        ),
      },
      fieldName: 'filter[status_code]',
      label: $t('admin.system.operationLog.statusCode'),
    },
    searchInput('ip', $t('admin.system.operationLog.ip'), {
      placeholder: $t('admin.system.operationLog.placeholder.searchIp'),
    }),
    searchDateRange({
      field: 'created_at',
      label: $t('admin.system.operationLog.createdAt'),
      placeholder: [
        $t('admin.system.operationLog.placeholder.startDate'),
        $t('admin.system.operationLog.placeholder.endDate'),
      ],
    }),
  ];
}
