// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils';

import { Button } from 'ant-design-vue';
import { beforeEach, expect, it, vi } from 'vitest';

import TenantStorageDrawer from '../TenantStorageDrawer.vue';

const api = vi.hoisted(() => ({
  drivers: vi.fn(),
  get: vi.fn(),
  save: vi.fn(),
  test: vi.fn(),
}));

vi.mock('@vben/icons', () => ({ IconifyIcon: { render: () => null } }));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('#/utils', () => ({
  useAccess: () => ({ hasAccessByCodes: () => true }),
}));
vi.mock('#/api/admin/configs', () => ({
  getStorageDriversApi: api.drivers,
  getTenantStorageConfigApi: api.get,
  testTenantStorageConnectionApi: api.test,
  updateTenantStorageConfigApi: api.save,
}));

beforeEach(() => {
  vi.resetAllMocks();
  api.drivers.mockResolvedValue([
    { name: 'qiniu-kodo', display_name: 'Qiniu fixture', is_available: true },
  ]);
});

function mountDrawer() {
  const wrapper = mount(TenantStorageDrawer);
  const action = (key: string) => {
    const button = wrapper
      .findAllComponents(Button)
      .find((candidate) => candidate.text() === `shared.storage.${key}`);
    if (!button) throw new Error(`Missing action: ${key}`);
    return button;
  };
  return { action, wrapper };
}

it('[behavioral] refuses to send the first enterprise form while reading a different enterprise', async () => {
  api.get.mockResolvedValueOnce({
    tenant_storage_mode: 'admin_override',
    tenant_storage_driver: 'qiniu-kodo',
    tenant_storage_root_path: 'enterprise-one-bucket',
    tenant_storage_options: { is_private: true, secret_key: '****' },
  });
  let failRead: (error: Error) => void = () => {
    throw new Error('The second enterprise request did not start');
  };
  api.get.mockImplementationOnce(
    () =>
      new Promise((_resolve, reject) => {
        failRead = reject;
      }),
  );
  const { action, wrapper } = mountDrawer();
  try {
    wrapper.vm.open({ id: 77, name: 'Enterprise one' });
    await flushPromises();
    expect(
      document.querySelector('input[placeholder="my-bucket"]'),
    ).toHaveProperty('value', 'enterprise-one-bucket');
    const oldTestAction = action('testConnection');

    wrapper.vm.open({ id: 88, name: 'Enterprise two' });
    action('save').vm.$emit('click');
    oldTestAction.vm.$emit('click');
    await flushPromises();
    expect(api.get.mock.calls).toEqual([[77], [88]]);
    failRead(new Error('Fictional second read failed'));
    await flushPromises();
    expect(document.querySelector('input[placeholder="my-bucket"]')).toBeNull();
    expect(action('save').element).toHaveProperty('disabled', true);
    action('save').vm.$emit('click');
    expect(api.save.mock.calls).toEqual([]);
    expect(api.test.mock.calls).toEqual([]);
  } finally {
    wrapper.unmount();
  }
});

it('[behavioral] saves custom mode without submitting connection fields', async () => {
  api.get.mockResolvedValue({
    tenant_storage_mode: 'custom',
    tenant_storage_driver: 'qiniu-kodo',
    tenant_storage_root_path: 'enterprise-owned-bucket',
    tenant_storage_options: { is_private: true, secret_key: '****' },
  });
  const { action, wrapper } = mountDrawer();
  try {
    wrapper.vm.open({ id: 77, name: 'Enterprise one' });
    await flushPromises();
    await action('save').trigger('click');
    await flushPromises();
    expect(api.save.mock.calls).toEqual([
      [
        77,
        {
          tenant_storage_mode: 'custom',
          tenant_storage_self_config_enabled: true,
        },
        { showSuccessMessage: true },
      ],
    ]);
  } finally {
    wrapper.unmount();
  }
});
