// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent, markRaw } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';

import { createPinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { usePluginSlotsStore } from '#/stores/plugin-slots';

import AdminConfigList from '../list.vue';

const calls = vi.hoisted(() => ({ detail: vi.fn(), groups: vi.fn() }));
vi.mock('#/api/admin/configs', () => ({
  generateFernetKeyApi: vi.fn(),
  getAdminConfigGroupDetailApi: calls.detail,
  getAdminConfigGroupsApi: calls.groups,
  getAdminSslDnsReadinessApi: vi.fn(),
  updateAdminConfigGroupApi: vi.fn(),
}));
vi.mock('#/components', () => ({
  ConfigForm: { template: '<div data-testid="ordinary-config-form" />' },
}));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('@vben/common-ui', () => ({
  Page: { template: '<div><slot /></div>' },
}));
vi.mock('@vben/icons', () => ({ IconifyIcon: { template: '<span />' } }));
vi.mock('../modules/PlatformStoragePanel.vue', () => ({
  default: { template: '<div />' },
}));

const wecomForm = markRaw(
  defineComponent({ template: '<div data-testid="wecom-config-form" />' }),
);

async function openSettings(allowed: boolean) {
  const path = '/admin/system-mgmt/configs';
  const pinia = createPinia();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ component: AdminConfigList, path }],
  });
  await router.push({
    path,
    query: {
      group: 'plugin-settings',
      tab: 'wecom-admin-login-wecom-login-admin-config',
    },
  });
  const slotsStore = usePluginSlotsStore(pinia);
  slotsStore.settingsTabs = allowed
    ? [
        {
          component: wecomForm,
          name: 'wecom-login-admin-config',
          pluginName: 'wecom-admin-login',
          title: 'WeCom Login',
        },
      ]
    : [];
  const wrapper = mount(AdminConfigList, {
    global: {
      directives: { access: {} },
      plugins: [pinia, router],
      stubs: {
        'a-tab-pane': {
          props: ['tab'],
          template: '<div>{{ tab }}<slot /></div>',
        },
        'a-tabs': { template: '<div><slot /></div>' },
        Button: true,
        Card: { template: '<div><slot name="title" /><slot /></div>' },
        ConfigGroupSidebar: true,
        Empty: true,
        Spin: { template: '<div><slot /></div>' },
      },
    },
  });
  await flushPromises();
  return { router, wrapper };
}

describe('admin system config plugin settings', () => {
  beforeEach(() => {
    calls.groups
      .mockReset()
      .mockResolvedValue([
        { code: 'base', config_count: 0, name: 'Base', sort_order: 10 },
      ]);
    calls.detail.mockReset().mockResolvedValue({ configs: [] });
  });

  it('opens the authorized WeCom tab without loading a generic config group', async () => {
    const { router, wrapper } = await openSettings(true);
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      true,
    );
    expect(calls.detail).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('does not render the WeCom tab without a visible authorized slot', async () => {
    const { router, wrapper } = await openSettings(false);
    expect(router.currentRoute.value.query.group).toBe('base');
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      false,
    );
    expect(calls.detail).toHaveBeenCalledExactlyOnceWith('base');
    wrapper.unmount();
  });
});
