// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils';
import { createMemoryHistory, createRouter } from 'vue-router';

import { Button } from 'ant-design-vue';
import { expect, it, vi } from 'vitest';

import PlatformStoragePanel from '../PlatformStoragePanel.vue';

const api = vi.hoisted(() => ({
  detail: vi.fn(),
  save: vi.fn(),
  test: vi.fn(),
}));

vi.mock('@vben/icons', () => ({ IconifyIcon: { render: () => null } }));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('#/utils/access', () => ({
  useAccess: () => ({ hasAccessByCodes: () => true }),
}));
vi.mock('#/components', () => ({
  ConfigForm: { render: () => null },
}));
vi.mock(
  '#/components/business/storage-migration/StorageSwitchImpactModal.vue',
  () => ({ default: { render: () => null } }),
);
vi.mock('#/api/admin/configs', () => ({
  getAdminConfigGroupDetailApi: api.detail,
  getStorageDriversApi: async () => [],
  testStorageConnectionApi: api.test,
  updateAdminConfigGroupApi: api.save,
}));

it('[behavioral] only enables platform saving after storage settings load', async () => {
  api.detail.mockRejectedValueOnce(new Error('Fictional storage read failed'));
  api.detail.mockResolvedValue({
    configs: [{ key: 'platform_storage_driver', value: 'local' }],
  });
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: { render: () => null } }],
  });
  await router.push('/');
  const wrapper = mount(PlatformStoragePanel, {
    global: { plugins: [router] },
  });
  const panel = wrapper.vm as unknown as {
    loaded: boolean;
    onSave: () => Promise<void>;
  };
  try {
    await flushPromises();
    expect(panel.loaded).toBe(false);
    expect(wrapper.text()).toContain('shared.storage.configLoadFailed');
    await panel.onSave();
    expect(api.save.mock.calls).toEqual([]);
    expect(api.test.mock.calls).toEqual([]);

    const retry = wrapper
      .findAllComponents(Button)
      .find((button) => button.text() === 'shared.common.refresh');
    if (!retry) throw new Error('Missing retry action');
    await retry.trigger('click');
    await flushPromises();
    expect(panel.loaded).toBe(true);
    expect(wrapper.text()).not.toContain('shared.storage.configLoadFailed');
    await panel.onSave();
    expect(api.save).toHaveBeenCalledWith(
      'platform_storage',
      {
        platform_storage_base_url: '',
        platform_storage_driver: 'local',
        platform_storage_options: {},
        platform_storage_root_path: '',
      },
      { showSuccessMessage: true },
    );
  } finally {
    wrapper.unmount();
  }
});
