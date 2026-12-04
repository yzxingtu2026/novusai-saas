export const PLUGIN_SETTINGS_GROUP = 'plugin-settings';
export const PLUGIN_SETTINGS_TAB_QUERY_KEY = 'tab';
export const WECOM_ADMIN_LOGIN_PLUGIN = 'wecom-admin-login';

export const WECOM_LOGIN_SETTINGS = {
  admin: {
    accessCodes: [
      'plugin.wecom-admin-login.wecom_login_config:view',
      'plugin.wecom-admin-login.wecom_login_config:configure',
    ],
    configAccessCode: 'platform_config:groups',
    legacyPath: '/admin/plugins/wecom-admin-login',
    menuAccessCode: 'menu:admin.platform_config',
    path: '/admin/system/configs',
    tab: 'wecom-login-admin-config',
  },
  tenant: {
    accessCodes: [
      'plugin.wecom-admin-login.wecom_login_config_tenant:view',
      'plugin.wecom-admin-login.wecom_login_config_tenant:configure',
    ],
    configAccessCode: 'tenant_config:groups',
    legacyPath: '/tenant/plugins/wecom-admin-login',
    menuAccessCode: 'menu:tenant.tenant_config',
    path: '/tenant/system-mgmt/configs',
    tab: 'wecom-login-tenant-config',
  },
};

export type WecomLoginSettingsSide = keyof typeof WECOM_LOGIN_SETTINGS;

export function wecomLoginSettingsLocation(side: WecomLoginSettingsSide) {
  const settings = WECOM_LOGIN_SETTINGS[side];
  return {
    path: settings.path,
    query: {
      group: PLUGIN_SETTINGS_GROUP,
      [PLUGIN_SETTINGS_TAB_QUERY_KEY]: `${WECOM_ADMIN_LOGIN_PLUGIN}-${settings.tab}`,
    },
  };
}

export function isLegacyWecomLoginSettingsPath(path: string) {
  const normalized = path.replace(/\/$/, '').toLowerCase();
  return (
    normalized === WECOM_LOGIN_SETTINGS.admin.legacyPath ||
    normalized === WECOM_LOGIN_SETTINGS.tenant.legacyPath
  );
}
