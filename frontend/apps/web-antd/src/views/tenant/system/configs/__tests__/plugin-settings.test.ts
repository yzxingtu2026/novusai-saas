// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent, markRaw } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';

import { createPinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { usePluginSlotsStore } from '#/stores/plugin-slots';

import TenantConfigList from '../list.vue';

const calls = vi.hoisted(() => ({ detail: vi.fn(), groups: vi.fn() }));
vi.mock('#/api/tenant/configs', () => ({
  getTenantConfigGroupDetailApi: calls.detail,
  getTenantConfigGroupsApi: calls.groups,
  updateTenantConfigGroupApi: vi.fn(),
}));
vi.mock('#/components', () => ({
  ConfigForm: { template: '<div data-testid="ordinary-config-form" />' },
}));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('@vben/common-ui', () => ({
  Page: { template: '<div><slot /></div>' },
}));
vi.mock('@vben/icons', () => ({ IconifyIcon: { template: '<span />' } }));
vi.mock('../../storage/index.vue', () => ({
  default: { template: '<div />' },
}));

const wecomForm = markRaw(
  defineComponent({ template: '<div data-testid="wecom-config-form" />' }),
);

function slot() {
  return {
    component: wecomForm,
    name: 'wecom-login-tenant-config',
    pluginName: 'wecom-admin-login',
    title: 'WeCom Login',
  };
}

async function openSettings(allowed: boolean, requestedGroup?: string) {
  const path = '/tenant/system-mgmt/configs';
  const pinia = createPinia();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ component: TenantConfigList, path }],
  });
  await router.push({ path, query: { group: requestedGroup } });
  const slotsStore = usePluginSlotsStore(pinia);
  slotsStore.settingsTabs = allowed ? [slot()] : [];
  const wrapper = mount(TenantConfigList, {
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
        Spin: { template: '<div><slot /></div>' },
      },
    },
  });
  await flushPromises();
  return { router, slotsStore, wrapper };
}

describe('tenant system config plugin settings', () => {
  beforeEach(() => {
    calls.groups
      .mockReset()
      .mockResolvedValue([
        { code: 'base', config_count: 0, name: 'Base', sort_order: 10 },
      ]);
    calls.detail.mockReset().mockResolvedValue({ configs: [] });
  });

  it('opens the authorized WeCom tab on the settings page without loading a generic group', async () => {
    const { router, slotsStore, wrapper } = await openSettings(
      true,
      'plugin-settings',
    );
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      true,
    );
    expect(wrapper.text()).toContain('WeCom Login');
    expect(calls.detail).not.toHaveBeenCalled();

    slotsStore.settingsTabs = [];
    await flushPromises();
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      false,
    );
    expect(router.currentRoute.value.query.group).toBe('base');
    expect(calls.detail).toHaveBeenCalledExactlyOnceWith('base');
    wrapper.unmount();
  });

  it('falls back to normal settings when the role cannot see a plugin tab', async () => {
    const { router, wrapper } = await openSettings(false, 'plugin-settings');
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      false,
    );
    expect(wrapper.text()).not.toContain('shared.config.page.plugin_settings');
    expect(calls.detail).toHaveBeenCalledExactlyOnceWith('base');
    wrapper.unmount();
  });

  it('preserves an onboarding deep link until the authorized tab arrives', async () => {
    const { router, slotsStore, wrapper } = await openSettings(
      false,
      'plugin-settings',
    );
    expect(wrapper.find('[data-testid="ordinary-config-form"]').exists()).toBe(
      true,
    );
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');

    slotsStore.settingsTabs = [slot()];
    await flushPromises();
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      true,
    );
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');
    expect(calls.detail).toHaveBeenCalledExactlyOnceWith('base');
    wrapper.unmount();
  });

  it('opens the plugin tab from the sidebar when the normal group list fails', async () => {
    calls.groups.mockRejectedValueOnce(new Error('Fixture unavailable'));
    const { router, wrapper } = await openSettings(true);
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      false,
    );
    const item = wrapper
      .findAll('.group-item')
      .find((entry) =>
        entry.text().includes('shared.config.page.plugin_settings'),
      );
    if (!item) throw new Error('Missing plugin settings sidebar item');
    await item.trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      true,
    );
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');
    expect(calls.detail).not.toHaveBeenCalled();
    wrapper.unmount();
  });
});
