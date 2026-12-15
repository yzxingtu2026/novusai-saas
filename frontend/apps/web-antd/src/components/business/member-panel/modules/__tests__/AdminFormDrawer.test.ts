// @vitest-environment happy-dom
// Test type: behavioral
// Verifies: organization member AI switch permission controls submitted payload.
import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent, h } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

import AdminFormDrawer from '../AdminFormDrawer.vue';

const mocks = vi.hoisted(() => ({
  hasManageAiPermission: false,
  createMemberApi: vi.fn(),
  currentDrawerData: undefined as Record<string, unknown> | undefined,
  drawerTitle: '',
  formValues: {} as Record<string, unknown>,
  schema: [] as unknown[],
  translations: {} as Record<string, string>,
  onConfirm: undefined as (() => Promise<void> | void) | undefined,
  onOpenChange: undefined as
    | ((open: boolean) => Promise<void> | void)
    | undefined,
  updateMemberApi: vi.fn(),
}));

vi.mock('#/components/business/file-picker', () => ({
  FilePicker: { name: 'FilePicker', render: () => null },
}));

vi.mock('#/locales', () => ({
  $t: (key: string) => mocks.translations[key] ?? key,
}));

vi.mock('#/utils', () => ({
  useAccess: () => ({
    hasAccessByCodes: (codes: string[]) =>
      codes.includes('organization:manage_member_ai') &&
      mocks.hasManageAiPermission,
  }),
}));

vi.mock('#/utils/image', () => ({
  toAttachmentImageUrl: (value: string) => value,
}));

vi.mock('#/api', () => ({
  adminApi: {
    createMemberApi: mocks.createMemberApi,
    smartUploadFile: vi.fn(),
    updateMemberApi: mocks.updateMemberApi,
  },
  tenantApi: {
    createTenantMemberApi: vi.fn(),
    getAllTenantPermissionRoleListApi: vi.fn().mockResolvedValue([]),
    smartUploadFile: vi.fn(),
    updateTenantMemberApi: vi.fn(),
  },
}));

vi.mock('#/adapter/form', () => {
  const FormStub = defineComponent({
    name: 'FormStub',
    template: '<form data-testid="member-form"></form>',
  });
  return {
    z: {
      string: () => ({
        min: () => ({
          refine: () => ({}),
        }),
      }),
    },
    useVbenForm: () => [
      FormStub,
      {
        getValues: vi.fn(async () => ({ ...mocks.formValues })),
        resetForm: vi.fn(async () => {
          Object.keys(mocks.formValues).forEach((key) => {
            Reflect.deleteProperty(mocks.formValues, key);
          });
        }),
        setState: vi.fn((state: { schema?: unknown[] }) => {
          mocks.schema = state.schema ?? [];
        }),
        setValues: vi.fn((values: Record<string, unknown>) => {
          Object.assign(mocks.formValues, values);
        }),
        validate: vi.fn(async () => ({ valid: true })),
      },
    ],
  };
});

vi.mock('@vben/common-ui', () => ({
  useVbenDrawer: (options: {
    onConfirm: () => Promise<void> | void;
    onOpenChange: (open: boolean) => Promise<void> | void;
  }) => {
    mocks.onConfirm = options.onConfirm;
    mocks.onOpenChange = options.onOpenChange;
    const DrawerStub = defineComponent({
      name: 'DrawerStub',
      props: ['title'],
      setup(props, { slots }) {
        return () => {
          mocks.drawerTitle = String(props.title ?? '');
          return h('div', slots.default?.());
        };
      },
    });
    return [
      DrawerStub,
      {
        close: vi.fn(),
        getData: vi.fn(() => mocks.currentDrawerData),
        lock: vi.fn(),
        open: vi.fn(() => mocks.onOpenChange?.(true)),
        setData: vi.fn((data: Record<string, unknown>) => {
          mocks.currentDrawerData = data;
          return {
            open: () => mocks.onOpenChange?.(true),
          };
        }),
        unlock: vi.fn(),
      },
    ];
  },
}));

vi.mock('@vben/icons', () => ({
  IconifyIcon: defineComponent({
    name: 'IconifyIconStub',
    template: '<span />',
  }),
}));

vi.mock('ant-design-vue', () => ({
  Avatar: defineComponent({
    name: 'AvatarStub',
    template: '<div><slot /></div>',
  }),
  message: {
    error: vi.fn(),
    success: vi.fn(),
  },
  Spin: defineComponent({
    name: 'SpinStub',
    template: '<span />',
  }),
  Upload: defineComponent({
    name: 'UploadStub',
    template: '<div><slot /></div>',
  }),
}));

async function openCreateAndSubmit(options: {
  hasManageAiPermission: boolean;
  nodeCanManageAi: boolean;
}) {
  mocks.hasManageAiPermission = options.hasManageAiPermission;
  const wrapper = mount(AdminFormDrawer, {
    props: {
      apiPrefix: 'admin',
      canManageAi: options.nodeCanManageAi,
      nodeId: 5,
      nodeName: 'Ops',
    },
  });

  (
    wrapper.vm as typeof wrapper.vm & {
      openCreate: (options?: { lockOrgNode?: boolean }) => void;
    }
  ).openCreate({ lockOrgNode: true });
  await flushPromises();

  Object.assign(mocks.formValues, {
    ai_enabled: false,
    email: 'ops@example.com',
    is_active: true,
    nickname: 'Ops',
    org_node_id: 5,
    password: 'secret123',
    phone: null,
    username: 'ops_admin',
  });

  await mocks.onConfirm?.();
  await flushPromises();
}

async function openEditAndSubmit(options: {
  hasManageAiPermission: boolean;
  recordCanManageAi: boolean;
  selectedOrgNodeId: number;
}) {
  mocks.hasManageAiPermission = options.hasManageAiPermission;
  const wrapper = mount(AdminFormDrawer, {
    props: {
      apiPrefix: 'admin',
      canManageAi: true,
      nodeId: 5,
      nodeName: 'Ops',
    },
  });

  (
    wrapper.vm as typeof wrapper.vm & {
      openEdit: (record: Record<string, unknown>) => void;
    }
  ).openEdit({
    aiEnabled: false,
    avatar: '27',
    canManageAi: options.recordCanManageAi,
    email: 'ops@example.com',
    id: 33,
    isActive: true,
    nickname: 'Ops',
    orgNodeId: 5,
    orgNodeName: 'Ops',
    username: 'ops_admin',
  });
  await flushPromises();

  Object.assign(mocks.formValues, {
    ai_enabled: false,
    email: 'ops@example.com',
    is_active: true,
    nickname: 'Ops',
    org_node_id: options.selectedOrgNodeId,
    phone: null,
  });

  await mocks.onConfirm?.();
  await flushPromises();
}

describe('adminFormDrawer AI switch permission', () => {
  beforeEach(() => {
    mocks.hasManageAiPermission = false;
    mocks.createMemberApi.mockReset();
    mocks.createMemberApi.mockResolvedValue({});
    mocks.updateMemberApi.mockReset();
    mocks.updateMemberApi.mockResolvedValue({});
    mocks.currentDrawerData = undefined;
    mocks.drawerTitle = '';
    mocks.onConfirm = undefined;
    mocks.onOpenChange = undefined;
    mocks.schema = [];
    mocks.translations = {
      'shared.common.disabled': '已禁用',
      'shared.common.enabled': '已启用',
      'shared.memberPanel.form.createTitle': '新增账号',
      'shared.memberPanel.form.editTitle': '编辑账号',
    };
    Object.keys(mocks.formValues).forEach((key) => {
      Reflect.deleteProperty(mocks.formValues, key);
    });
  });

  it('omits ai_enabled when current admin lacks organization:manage_member_ai', async () => {
    await openCreateAndSubmit({
      hasManageAiPermission: false,
      nodeCanManageAi: true,
    });

    expect(mocks.createMemberApi).toHaveBeenCalledWith(
      5,
      {
        email: 'ops@example.com',
        is_active: true,
        nickname: 'Ops',
        org_node_id: 5,
        password: 'secret123',
        phone: null,
        username: 'ops_admin',
      },
      {
        showSuccessMessage: true,
        successMessage: 'ui.actionMessage.createSuccess',
      },
    );
  });

  it('omits ai_enabled when current admin has permission but is not responsible for the node', async () => {
    await openCreateAndSubmit({
      hasManageAiPermission: true,
      nodeCanManageAi: false,
    });

    expect(mocks.createMemberApi).toHaveBeenCalledWith(
      5,
      {
        email: 'ops@example.com',
        is_active: true,
        nickname: 'Ops',
        org_node_id: 5,
        password: 'secret123',
        phone: null,
        username: 'ops_admin',
      },
      {
        showSuccessMessage: true,
        successMessage: 'ui.actionMessage.createSuccess',
      },
    );
  });

  it('submits ai_enabled=false when current admin has permission and node responsibility', async () => {
    await openCreateAndSubmit({
      hasManageAiPermission: true,
      nodeCanManageAi: true,
    });

    expect(mocks.createMemberApi).toHaveBeenCalledWith(
      5,
      {
        ai_enabled: false,
        email: 'ops@example.com',
        is_active: true,
        nickname: 'Ops',
        org_node_id: 5,
        password: 'secret123',
        phone: null,
        username: 'ops_admin',
      },
      {
        showSuccessMessage: true,
        successMessage: 'ui.actionMessage.createSuccess',
      },
    );
  });

  it('submits ai_enabled=false on edit when the selected node is still manageable', async () => {
    await openEditAndSubmit({
      hasManageAiPermission: true,
      recordCanManageAi: true,
      selectedOrgNodeId: 5,
    });

    expect(mocks.updateMemberApi).toHaveBeenCalledWith(
      5,
      33,
      {
        ai_enabled: false,
        avatar: '27',
        email: 'ops@example.com',
        is_active: true,
        nickname: 'Ops',
        org_node_id: 5,
        phone: null,
      },
      {
        showSuccessMessage: true,
        successMessage: 'ui.actionMessage.updateSuccess',
      },
    );
  });

  it('omits ai_enabled on edit when moving the member to another node', async () => {
    await openEditAndSubmit({
      hasManageAiPermission: true,
      recordCanManageAi: true,
      selectedOrgNodeId: 9,
    });

    expect(mocks.updateMemberApi).toHaveBeenCalledWith(
      5,
      33,
      {
        avatar: '27',
        email: 'ops@example.com',
        is_active: true,
        nickname: 'Ops',
        org_node_id: 9,
        phone: null,
      },
      {
        showSuccessMessage: true,
        successMessage: 'ui.actionMessage.updateSuccess',
      },
    );
  });

  it.each([
    {
      apiPrefix: 'admin' as const,
      locale: 'zh-CN',
      createTitle: '新增账号',
      editTitle: '编辑账号',
      enabled: '已启用',
      disabled: '已禁用',
    },
    {
      apiPrefix: 'tenant' as const,
      locale: 'zh-CN',
      createTitle: '新增账号',
      editTitle: '编辑账号',
      enabled: '已启用',
      disabled: '已禁用',
    },
    {
      apiPrefix: 'admin' as const,
      locale: 'en-US',
      createTitle: 'Create Account',
      editTitle: 'Edit Account',
      enabled: 'Enabled',
      disabled: 'Disabled',
    },
    {
      apiPrefix: 'tenant' as const,
      locale: 'en-US',
      createTitle: 'Create Account',
      editTitle: 'Edit Account',
      enabled: 'Enabled',
      disabled: 'Disabled',
    },
  ])(
    'renders shared admin form labels for $apiPrefix in $locale',
    async (expected) => {
      mocks.translations = {
        'shared.common.disabled': expected.disabled,
        'shared.common.enabled': expected.enabled,
        'shared.memberPanel.form.createTitle': expected.createTitle,
        'shared.memberPanel.form.editTitle': expected.editTitle,
      };
      const wrapper = mount(AdminFormDrawer, {
        props: { apiPrefix: expected.apiPrefix, nodeId: 5, nodeName: 'Ops' },
      });

      expect(mocks.drawerTitle).toBe(expected.createTitle);
      (
        wrapper.vm as typeof wrapper.vm & {
          openEdit: (record: Record<string, unknown>) => void;
        }
      ).openEdit({
        id: 3,
        isActive: true,
        nickname: 'Operator',
        orgNodeId: 5,
        orgNodeName: 'Ops',
        username: 'operator',
      });
      await flushPromises();

      expect(mocks.drawerTitle).toBe(expected.editTitle);
      const statusField = mocks.schema.find(
        (item) => (item as { fieldName?: string }).fieldName === 'is_active',
      ) as
        | undefined
        | {
            componentProps?: {
              options?: Array<{ label: string; value: boolean }>;
            };
          };
      expect(statusField?.componentProps?.options).toEqual([
        { label: expected.enabled, value: true },
        { label: expected.disabled, value: false },
      ]);
      wrapper.unmount();
    },
  );
});
