// @vitest-environment happy-dom
// Test type: behavioral
import { flushPromises, mount } from '@vue/test-utils';

import { beforeEach, describe, expect, it, vi } from 'vitest';

import PermissionsModal from '../modules/PermissionsModal.vue';

const fixture = vi.hoisted(() => ({
  modal: {} as {
    onConfirm: () => Promise<void>;
    onOpenChange: (open: boolean) => Promise<void>;
  },
  getAvailablePermissionsApi: vi.fn(),
  getTenantPlanPermissionsApi: vi.fn(),
  setTenantPlanPermissionsApi: vi.fn(),
}));

vi.mock('#/api', () => ({ adminApi: fixture }));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('@vben/common-ui', () => ({
  useVbenModal: (options: typeof fixture.modal) => {
    fixture.modal = options;
    return [
      { template: '<div><slot /></div>' },
      {
        close: vi.fn(),
        getData: () => ({ id: 42, name: 'Plan' }),
        lock: vi.fn(),
        unlock: vi.fn(),
      },
    ];
  },
}));

beforeEach(() => {
  vi.clearAllMocks();
  fixture.getAvailablePermissionsApi.mockResolvedValue([
    {
      children: [
        {
          code: 'operation:2',
          id: 2,
          name: 'Configure',
          parentId: 1,
          sortOrder: 20,
          type: 'operation',
        },
      ],
      code: 'menu:1',
      id: 1,
      name: 'Settings',
      parentId: null,
      sortOrder: 10,
      type: 'menu',
    },
  ]);
  fixture.getTenantPlanPermissionsApi.mockResolvedValue([{ id: 1 }, { id: 2 }]);
  fixture.setTenantPlanPermissionsApi.mockResolvedValue(undefined);
});

describe('tenant plan permission modal', () => {
  it('preserves tree metadata and saves only explicit IDs', async () => {
    const wrapper = mount(PermissionsModal, {
      global: {
        stubs: {
          PermissionSelector: true,
          Spin: { template: '<div><slot /></div>' },
        },
      },
    });
    await fixture.modal.onOpenChange(true);
    await flushPromises();

    const selector = wrapper.findComponent({ name: 'PermissionSelector' });
    expect(selector.props('permissions')).toEqual([
      expect.objectContaining({
        sortOrder: 10,
        type: 'menu',
        children: [
          expect.objectContaining({ sortOrder: 20, type: 'operation' }),
        ],
      }),
    ]);
    expect(selector.props('modelValue')).toEqual([1, 2]);

    await fixture.modal.onConfirm();
    expect(fixture.setTenantPlanPermissionsApi).toHaveBeenCalledExactlyOnceWith(
      42,
      { permission_ids: [1, 2] },
    );
    wrapper.unmount();
  });
});
