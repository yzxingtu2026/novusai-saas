// @vitest-environment happy-dom
/* eslint-disable vue/one-component-per-file, vue/require-prop-types */
import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent, h } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

import OrgNodeDialog from '../OrgNodeDialog.vue';
import { filterPermissionTree } from '../permission-boundary';

const mocks = vi.hoisted(() => ({
  create: vi.fn(),
  detail: vi.fn(),
  tree: vi.fn(),
  permissionTree: vi.fn(),
  update: vi.fn(),
}));

vi.mock('#/locales', () => ({
  $t: (key: string) => key,
}));

vi.mock('@vben/icons', () => ({
  IconifyIcon: defineComponent({ render: () => h('span') }),
}));

vi.mock('#/api/admin/organization', () => ({
  createOrganizationNodeApi: mocks.create,
  getOrganizationNodeDetailApi: mocks.detail,
  getOrganizationTreeApi: mocks.tree,
  updateOrganizationNodeApi: mocks.update,
}));

vi.mock('#/api/tenant/organization', () => ({
  createTenantOrganizationNodeApi: mocks.create,
  getTenantOrganizationNodeDetailApi: mocks.detail,
  getTenantOrganizationTreeApi: mocks.tree,
  updateTenantOrganizationNodeApi: mocks.update,
}));

vi.mock('#/api/admin/permission', () => ({
  getPermissionTreeApi: mocks.permissionTree,
}));
vi.mock('#/api/tenant/permission', () => ({
  getTenantPermissionTreeApi: mocks.permissionTree,
}));

vi.mock(
  '#/components/business/permission-selector',
  async (importOriginal) => ({
    ...(await importOriginal<object>()),
    PermissionSelector: defineComponent({
      name: 'PermissionSelectorStub',
      props: ['permissions', 'modelValue'],
      render() {
        return h('div', { 'data-testid': 'permission-selector' });
      },
    }),
  }),
);

vi.mock('ant-design-vue', () => {
  const passthrough = (name: string) =>
    defineComponent({
      name,
      render() {
        return h('div', this.$slots.default?.());
      },
    });
  return {
    Alert: passthrough('AlertStub'),
    Checkbox: passthrough('CheckboxStub'),
    Form: defineComponent({
      name: 'FormStub',
      setup(_, { expose, slots }) {
        expose({
          validate: async () => undefined,
          resetFields: () => undefined,
        });
        return () => h('div', slots.default?.());
      },
    }),
    FormItem: passthrough('FormItemStub'),
    Input: passthrough('InputStub'),
    InputNumber: passthrough('InputNumberStub'),
    Modal: defineComponent({
      name: 'ModalStub',
      emits: ['ok'],
      setup(_, { emit, slots }) {
        return () =>
          h('div', [
            slots.default?.(),
            h('button', {
              'data-testid': 'save',
              onClick: () => emit('ok'),
            }),
          ]);
      },
    }),
    Radio: passthrough('RadioStub'),
    RadioGroup: passthrough('RadioGroupStub'),
    Select: passthrough('SelectStub'),
    SelectOption: passthrough('SelectOptionStub'),
    Spin: passthrough('SpinStub'),
    Switch: passthrough('SwitchStub'),
    Textarea: passthrough('TextareaStub'),
    TreeSelect: passthrough('TreeSelectStub'),
  };
});

const catalog = [10, 20, 99].map((id) => ({
  id,
  code: `p:${id}`,
  name: `Permission ${id}`,
  type: 'menu' as const,
  parentId: null,
  sortOrder: id,
}));

function openDialog(
  options: { apiPrefix?: 'admin' | 'tenant'; mode?: 'create' | 'edit' } = {},
) {
  return mount(OrgNodeDialog, {
    props: {
      apiPrefix: options.apiPrefix ?? 'admin',
      canAssignPermissions: true,
      mode: options.mode ?? 'create',
      nodeId: options.mode === 'edit' ? 2 : null,
      open: false,
      parentId: 1,
      parentType: 'department',
    },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.tree.mockResolvedValue([]);
  mocks.permissionTree.mockResolvedValue(catalog);
  mocks.detail.mockImplementation(async (id: number) =>
    id === 1
      ? { id: 1, permissionIds: [10, 20] }
      : {
          id: 2,
          parentId: 1,
          name: 'Child',
          type: 'department',
          permissionIds: [10, 99],
          isActive: true,
          sortOrder: 0,
        },
  );
  mocks.create.mockResolvedValue({ id: 2, name: 'Child', type: 'department' });
  mocks.update.mockResolvedValue({ id: 2, name: 'Child', type: 'department' });
});

describe('org node dialog parent permission boundary', () => {
  it('keeps an allowed operation visible when its menu ancestor is absent', () => {
    const [menu, operation] = catalog;
    if (!menu || !operation) throw new TypeError('Missing permission fixtures');
    const tree = [{ ...menu, children: [{ ...operation, parentId: 10 }] }];
    expect(
      filterPermissionTree(tree, new Set([20])).map((node) => node.id),
    ).toEqual([20]);
  });
  it.each(['admin', 'tenant'] as const)(
    'starts new %s children unchecked and sends the chosen direct IDs',
    async (apiPrefix) => {
      const wrapper = openDialog({ apiPrefix });
      await wrapper.setProps({ open: true });
      await flushPromises();
      const selector = wrapper.findComponent({
        name: 'PermissionSelectorStub',
      });
      expect(
        (selector.props('permissions') as typeof catalog).map(
          (node) => node.id,
        ),
      ).toEqual([10, 20]);
      expect(selector.props('modelValue')).toEqual([]);
      selector.vm.$emit('update:modelValue', [20]);
      await wrapper.find('[data-testid="save"]').trigger('click');
      await flushPromises();
      expect(mocks.create).toHaveBeenCalledWith(
        expect.objectContaining({ permission_ids: [20] }),
      );
    },
  );

  it('filters explicit initial choices to the available parent scope', async () => {
    const wrapper = openDialog();
    await wrapper.setProps({
      initialData: { permissionIds: [10, 99] },
      open: true,
    });
    await flushPromises();
    expect(
      wrapper
        .getComponent({ name: 'PermissionSelectorStub' })
        .props('modelValue'),
    ).toEqual([10]);
  });

  it('shows the legacy child grants and omits permissions from a metadata save', async () => {
    const wrapper = openDialog({ mode: 'edit' });
    await wrapper.setProps({ open: true });
    await flushPromises();
    const selector = wrapper.getComponent({ name: 'PermissionSelectorStub' });
    expect(selector.props('modelValue')).toEqual([10, 99]);
    await wrapper.find('[data-testid="save"]').trigger('click');
    await flushPromises();
    expect(mocks.update).toHaveBeenCalledExactlyOnceWith(
      2,
      expect.not.objectContaining({ permission_ids: expect.anything() }),
    );
    expect(mocks.update.mock.calls[0]?.[1]).not.toHaveProperty(
      'permission_ids',
    );
  });

  it('persists explicit removal and keeps the other existing grant', async () => {
    const wrapper = openDialog({ mode: 'edit' });
    await wrapper.setProps({ open: true });
    await flushPromises();
    const selector = wrapper.getComponent({ name: 'PermissionSelectorStub' });
    selector.vm.$emit('update:modelValue', [99]);
    await wrapper.get('[data-testid="save"]').trigger('click');
    await flushPromises();
    expect(mocks.update).toHaveBeenCalledWith(
      2,
      expect.objectContaining({ permission_ids: [99] }),
    );
  });

  it('blocks new grants removed from the parent while preserving legacy selections', async () => {
    const wrapper = openDialog({ mode: 'edit' });
    await wrapper.setProps({ open: true });
    await flushPromises();
    const selector = wrapper.getComponent({ name: 'PermissionSelectorStub' });
    selector.vm.$emit('update:modelValue', [10, 99, 20]);
    mocks.detail.mockResolvedValueOnce({ id: 1, permissionIds: [10] });
    await wrapper.get('[data-testid="save"]').trigger('click');
    await flushPromises();
    expect(mocks.update).not.toHaveBeenCalled();
    expect(selector.props('modelValue')).toEqual([10, 99]);
  });

  it('ignores save until the permission scope has loaded', async () => {
    let resolveParent: (value: { permissionIds: number[] }) => void = () => {};
    const pendingParent = new Promise<{ permissionIds: number[] }>(
      (resolve) => {
        resolveParent = resolve;
      },
    );
    mocks.detail.mockReturnValueOnce(pendingParent);
    const wrapper = openDialog();
    await wrapper.setProps({ open: true });
    await wrapper.get('[data-testid="save"]').trigger('click');
    await flushPromises();
    expect(mocks.create).not.toHaveBeenCalled();
    resolveParent({ permissionIds: [20] });
    await flushPromises();
    expect(
      wrapper
        .getComponent({ name: 'PermissionSelectorStub' })
        .props('modelValue'),
    ).toEqual([]);
  });

  it('keeps an explicitly empty selection and blocks save when parent refresh fails', async () => {
    const wrapper = openDialog();
    await wrapper.setProps({ open: true, initialData: { permissionIds: [] } });
    await flushPromises();
    expect(
      wrapper
        .findComponent({ name: 'PermissionSelectorStub' })
        .props('modelValue'),
    ).toEqual([]);
    mocks.detail.mockRejectedValueOnce(new Error('network'));
    await wrapper.find('[data-testid="save"]').trigger('click');
    await flushPromises();
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it('blocks save when the parent could not be read while opening', async () => {
    mocks.detail.mockRejectedValueOnce(new Error('network'));
    const wrapper = openDialog();
    await wrapper.setProps({ open: true });
    await flushPromises();
    await wrapper.find('[data-testid="save"]').trigger('click');
    await flushPromises();
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it('keeps the complete catalog for root nodes', async () => {
    const wrapper = openDialog();
    await wrapper.setProps({ open: true, parentId: null });
    await flushPromises();
    expect(
      (
        wrapper
          .findComponent({ name: 'PermissionSelectorStub' })
          .props('permissions') as typeof catalog
      ).map((node) => node.id),
    ).toEqual([10, 20, 99]);
    expect(mocks.detail).not.toHaveBeenCalled();
  });
});
