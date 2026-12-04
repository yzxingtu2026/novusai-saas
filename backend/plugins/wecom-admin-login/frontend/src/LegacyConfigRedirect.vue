<script setup lang="ts">
import { onMounted } from "vue";
import { useRoute, useRouter } from "vue-router";

const route = useRoute();
const router = useRouter();

onMounted(() => {
  const side = route.path.startsWith("/admin/") ? "admin" : "tenant";
  const resource =
    side === "admin" ? "wecom_login_config" : "wecom_login_config_tenant";
  const shared = (
    window as unknown as {
      NovusPluginShared?: { hasAccessByCodes?: (codes: string[]) => boolean };
    }
  ).NovusPluginShared;
  const canView =
    shared?.hasAccessByCodes?.([
      `plugin.wecom-admin-login.${resource}:view`,
      `plugin.wecom-admin-login.${resource}:configure`,
    ]) === true;

  if (!canView) {
    void router.replace(`/${side}/dashboard`);
    return;
  }

  void router.replace({
    path: `/${side}/system-mgmt/configs`,
    query: {
      group: "plugin-settings",
      tab: `wecom-admin-login-wecom-login-${side}-config`,
    },
  });
});
</script>

<template />
