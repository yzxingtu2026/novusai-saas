// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent, markRaw } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';

import { useAccessStore } from '@vben/stores';

import { createPinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { adminRoutes } from '#/router/routes/admin';
import { tenantRoutes } from '#/router/routes/tenant';
import { usePluginSlotsStore } from '#/stores/plugin-slots';
import AdminConfigList from '#/views/admin/system/configs/list.vue';

import TenantConfigList from '../list.vue';

const calls = vi.hoisted(() => ({
  admin: { detail: vi.fn(), groups: vi.fn() },
  tenant: { detail: vi.fn(), groups: vi.fn() },
}));
vi.mock('#/api/tenant/configs', () => ({
  getTenantConfigGroupDetailApi: calls.tenant.detail,
  getTenantConfigGroupsApi: calls.tenant.groups,
  updateTenantConfigGroupApi: vi.fn(),
}));
vi.mock('#/api/admin/configs', () => ({
  generateFernetKeyApi: vi.fn(),
  getAdminConfigGroupDetailApi: calls.admin.detail,
  getAdminConfigGroupsApi: calls.admin.groups,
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
vi.mock('../../storage/index.vue', () => ({
  default: { template: '<div />' },
}));
vi.mock(
  '#/views/admin/system/configs/modules/PlatformStoragePanel.vue',
  () => ({
    default: { template: '<div />' },
  }),
);

const wecomForm = markRaw(
  defineComponent({ template: '<div data-testid="wecom-config-form" />' }),
);

const surfaces = [
  {
    side: 'admin',
    path: '/admin/system/configs',
    configAccessCode: 'platform_config:groups',
    wecomAccessCode: 'plugin.wecom-admin-login.wecom_login_config:view',
    component: AdminConfigList,
  },
  {
    side: 'tenant',
    path: '/tenant/system-mgmt/configs',
    configAccessCode: 'tenant_config:groups',
    wecomAccessCode: 'plugin.wecom-admin-login.wecom_login_config_tenant:view',
    component: TenantConfigList,
  },
] as const;
type Surface = (typeof surfaces)[number];

function slot(side: Surface['side']) {
  return {
    component: wecomForm,
    name: `wecom-login-${side}-config`,
    pluginName: 'wecom-admin-login',
    scope: side,
    title: 'WeCom Login',
  };
}

const otherPluginTab = {
  component: markRaw(defineComponent({ template: '<p>Other plugin form</p>' })),
  name: 'shared-settings',
  pluginName: 'demo-plugin',
  scope: 'both',
  title: 'Other plugin',
};

async function openSettings(
  surface: Surface,
  {
    allowed = true,
    canReadGroups = true,
    hasWecomSlot = allowed,
    requestedGroup,
    legacy = false,
  }: {
    allowed?: boolean;
    canReadGroups?: boolean;
    hasWecomSlot?: boolean;
    legacy?: boolean;
    requestedGroup?: string;
  } = {},
) {
  const { path } = surface;
  const pinia = createPinia();
  const accessStore = useAccessStore(pinia);
  accessStore.setAccessCodes([
    ...(canReadGroups ? [surface.configAccessCode] : []),
    ...(allowed ? [surface.wecomAccessCode] : []),
  ]);
  const realRoutes = surface.side === 'admin' ? adminRoutes : tenantRoutes;
  const settingsRoute = realRoutes
    .flatMap((record) => record.children ?? [])
    .find((record) => record.path === path);
  const legacyPath = `/${surface.side}/plugins/wecom-admin-login`;
  const legacyRoute = realRoutes
    .flatMap((record) => record.children ?? [])
    .find((record) => record.path === legacyPath);
  if (!settingsRoute || !legacyRoute)
    throw new Error('Missing actual WeCom routes');
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [settingsRoute, legacyRoute],
  });
  await router.push(
    legacy
      ? legacyPath
      : {
          path,
          query: {
            group: requestedGroup,
            tab:
              requestedGroup === 'plugin-settings'
                ? `wecom-admin-login-wecom-login-${surface.side}-config`
                : undefined,
          },
        },
  );
  const slotsStore = usePluginSlotsStore(pinia);
  slotsStore.settingsTabs = hasWecomSlot ? [slot(surface.side)] : [];
  const wrapper = mount(surface.component, {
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
  return { accessStore, router, slotsStore, wrapper };
}

describe.each(surfaces)('$side system config plugin settings', (surface) => {
  const transport = calls[surface.side];
  beforeEach(() => {
    transport.groups
      .mockReset()
      .mockResolvedValue([
        { code: 'base', config_count: 0, name: 'Base', sort_order: 10 },
      ]);
    transport.detail.mockReset().mockResolvedValue({ configs: [] });
  });

  it('opens the authorized WeCom tab on the settings page without loading a generic group', async () => {
    const { router, slotsStore, wrapper } = await openSettings(surface, {
      requestedGroup: 'plugin-settings',
    });
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      true,
    );
    expect(wrapper.text()).toContain('WeCom Login');
    expect(transport.detail).not.toHaveBeenCalled();

    slotsStore.settingsTabs = [];
    await flushPromises();
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      false,
    );
    expect(router.currentRoute.value.query.group).toBe('base');
    expect(transport.detail).toHaveBeenCalledExactlyOnceWith('base');
    wrapper.unmount();
  });

  it('falls back to normal settings when the role cannot see a plugin tab', async () => {
    const { router, wrapper } = await openSettings(surface, {
      allowed: false,
      hasWecomSlot: true,
      requestedGroup: 'plugin-settings',
    });
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      false,
    );
    expect(wrapper.text()).not.toContain('shared.config.page.plugin_settings');
    expect(transport.detail).toHaveBeenCalledExactlyOnceWith('base');
    wrapper.unmount();
  });

  it('preserves an onboarding deep link until the authorized tab arrives', async () => {
    const { router, slotsStore, wrapper } = await openSettings(surface, {
      hasWecomSlot: false,
      requestedGroup: 'plugin-settings',
    });
    expect(wrapper.find('[data-testid="ordinary-config-form"]').exists()).toBe(
      true,
    );
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');

    slotsStore.settingsTabs = [slot(surface.side), otherPluginTab];
    await flushPromises();
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      true,
    );
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');
    expect(wrapper.text()).toContain('Other plugin form');
    expect(transport.detail).toHaveBeenCalledExactlyOnceWith('base');
    wrapper.unmount();
  });

  it('opens the plugin tab from the sidebar when the normal group list fails', async () => {
    transport.groups.mockRejectedValueOnce(new Error('Fixture unavailable'));
    const { router, wrapper } = await openSettings(surface);
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      false,
    );
    const item = wrapper
      .findAll('.group-item')
      .find((entry) =>
        entry.text().includes('shared.config.page.plugin_settings'),
      );
    if (!item) throw new Error('Expected the plugin settings sidebar entry');
    await item.trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      true,
    );
    expect(router.currentRoute.value.query.group).toBe('plugin-settings');
    expect(transport.detail).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('redirects the old link to the real settings route for a WeCom-only role', async () => {
    const { router, wrapper } = await openSettings(surface, {
      canReadGroups: false,
      legacy: true,
    });

    expect(router.currentRoute.value).toMatchObject({
      meta: { accessCodes: expect.arrayContaining([surface.wecomAccessCode]) },
      path: surface.path,
      query: {
        group: 'plugin-settings',
        tab: `wecom-admin-login-wecom-login-${surface.side}-config`,
      },
    });
    expect(wrapper.findAll('[data-testid="wecom-config-form"]')).toHaveLength(
      1,
    );
    expect(transport.groups).not.toHaveBeenCalled();
    expect(transport.detail).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('gives a WeCom-only role the plugin tab without fetching other configuration', async () => {
    const { accessStore, router, slotsStore, wrapper } = await openSettings(
      surface,
      { canReadGroups: false, requestedGroup: 'base' },
    );
    slotsStore.settingsTabs = [slot(surface.side), otherPluginTab];
    await flushPromises();

    expect(router.currentRoute.value.query.group).toBe('plugin-settings');
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      true,
    );
    expect(wrapper.text()).not.toContain('Other plugin form');
    expect(wrapper.find('[data-testid="ordinary-config-form"]').exists()).toBe(
      false,
    );
    expect(transport.groups).not.toHaveBeenCalled();
    expect(transport.detail).not.toHaveBeenCalled();

    accessStore.setAccessCodes([]);
    await flushPromises();
    expect(wrapper.find('[data-testid="wecom-config-form"]').exists()).toBe(
      false,
    );
    expect(transport.groups).not.toHaveBeenCalled();
    wrapper.unmount();
  });
});
