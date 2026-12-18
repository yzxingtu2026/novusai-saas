// Test type: behavioral
import { flushPromises, shallowMount } from '@vue/test-utils';
import { nextTick } from 'vue';

import { afterEach, describe, expect, it, vi } from 'vitest';

import AdminLogDetail from '#/views/admin/system/operation-logs/modules/LogDetail.vue';
import TenantLogDetail from '#/views/tenant/system/operation-logs/modules/LogDetail.vue';

const state = vi.hoisted(() => ({
  handlers: [] as Array<{ onOpenChange: (open: boolean) => void }>,
  data: {} as { id?: number },
  adminGet: vi.fn(),
  tenantGet: vi.fn(),
}));

vi.mock('@vben/common-ui', () => ({
  useVbenDrawer: (options: { onOpenChange: (open: boolean) => void }) => {
    state.handlers.push(options);
    return [{ template: '<div><slot /></div>' }, { getData: () => state.data }];
  },
}));
vi.mock('#/api/admin/operation-log', () => ({
  getOperationLogDetailApi: state.adminGet,
}));
vi.mock('#/api/tenant/operation-log', () => ({
  getOperationLogDetailApi: state.tenantGet,
}));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('#/utils/common', () => ({ formatDate: (value: string) => value }));
vi.mock('@vben/icons', () => ({ IconifyIcon: { template: '<i />' } }));
vi.mock('#/components/business/identity-display', () => ({
  IdentitySummaryCard: { template: '<div />' },
}));
vi.mock('#/views/_shared/identity/IdentityTrigger.vue', () => ({
  default: { template: '<div />' },
}));
vi.mock('#/views/admin/system/operation-logs/data', () => ({
  createOperationLogIdentityModel: (value: unknown) => value,
  getMethodColor: () => 'blue',
  getStatusColor: () => 'green',
}));
vi.mock('#/views/tenant/system/operation-logs/data', () => ({
  getMethodColor: () => 'blue',
  getStatusColor: () => 'green',
  getUserTypeColor: () => 'blue',
  getUserTypeLabel: () => 'Tenant admin',
}));

function deferred() {
  let resolve!: (value: Record<string, unknown>) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<Record<string, unknown>>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

afterEach(() => {
  state.handlers.length = 0;
  state.data = {};
  state.adminGet.mockReset();
  state.tenantGet.mockReset();
});

describe.each([
  ['platform', AdminLogDetail, state.adminGet],
  ['tenant', TenantLogDetail, state.tenantGet],
] as const)('%s log detail', (_scope, Component, fetchDetail) => {
  it('clears old content and ignores late success or failure across switches', async () => {
    const first = deferred();
    const second = deferred();
    const third = deferred();
    fetchDetail
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)
      .mockReturnValueOnce(third.promise);
    const wrapper = shallowMount(Component, {
      global: { renderStubDefaultSlot: true },
    });
    const drawer = state.handlers.at(-1);
    if (!drawer) throw new Error('Detail drawer was not registered');

    state.data = { id: 1 };
    drawer.onOpenChange(true);
    state.data = { id: 2 };
    drawer.onOpenChange(true);
    second.resolve({
      id: 2,
      moduleLabel: '很长的模块译名',
      actionLabel: 'Long translated action',
      method: 'GET',
    });
    await flushPromises();
    expect(wrapper.text()).toContain('Long translated action');
    expect(wrapper.html()).toContain('title="Long translated action"');

    state.data = { id: 3 };
    drawer.onOpenChange(true);
    await flushPromises();
    expect(wrapper.text()).not.toContain('Long translated action');
    first.reject(new Error('late failure'));
    await flushPromises();
    expect(wrapper.text()).not.toContain('Long translated action');
    third.resolve({
      id: 3,
      module: 'raw_module',
      action: 'raw_action',
      method: 'GET',
    });
    await flushPromises();
    expect(wrapper.text()).toContain('raw_action');

    drawer.onOpenChange(false);
    await nextTick();
    expect(wrapper.text()).not.toContain('raw_action');
    state.data = {};
    drawer.onOpenChange(true);
    await flushPromises();
    expect(wrapper.text()).not.toContain('raw_action');
    wrapper.unmount();
  });
});
