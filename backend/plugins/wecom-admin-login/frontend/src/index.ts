import type { Component } from "vue";

import { enUS, zhCN } from "./locales";
import ConfigPage from "./ConfigPage.vue";
import LegacyConfigRedirect from "./LegacyConfigRedirect.vue";

interface PluginSharedApi {
  registerLocale?: (
    locale: string,
    prefix: string,
    messages: Record<string, unknown>,
  ) => void;
}

export function setup(): void {
  const shared = (window as unknown as { NovusPluginShared?: PluginSharedApi })
    .NovusPluginShared;
  if (!shared?.registerLocale) return;

  shared.registerLocale("zh-CN", "plugin.wecom-admin-login", zhCN);
  shared.registerLocale("zh", "plugin.wecom-admin-login", zhCN);
  shared.registerLocale("en-US", "plugin.wecom-admin-login", enUS);
  shared.registerLocale("en", "plugin.wecom-admin-login", enUS);
}

export const WeComAdminConfigPage = ConfigPage as Component;
export const WeComTenantConfigPage = ConfigPage as Component;
export const WeComLegacyConfigRedirect = LegacyConfigRedirect as Component;
