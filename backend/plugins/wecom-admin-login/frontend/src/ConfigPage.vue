<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";

import { $t, getPluginHostEndpoint, requestClient } from "@novus/plugin-shared";
import {
  Alert,
  Button,
  Card,
  Form,
  Input,
  message,
  Select,
  Switch,
} from "ant-design-vue";

interface StoredConfiguration {
  agent_id: string;
  callback_host: string;
  corp_id: string;
  enabled: boolean;
  secret_set: boolean;
}

interface ConfigurationInfo {
  callback_path: string;
  can_configure: boolean;
  config: null | StoredConfiguration;
  domains: string[];
}

interface ConnectionTest {
  credentials_valid: boolean;
  reason?: "connection_failed" | "invalid_callback_domain" | "untrusted_ip";
}

const route = useRoute();
const base = computed(() => {
  const side = getPluginHostEndpoint(route.path);
  return (side === "admin" || side === "tenant") &&
    route.path.replace(/\/+$/u, "") ===
      "/" + side + "/plugins/wecom-admin-login"
    ? "/" + side + "/login-provider"
    : "";
});
const requestOptions = {
  baseURL: window.location.origin,
  showCodeMessage: false,
  showErrorMessage: false,
  skipAuthRecovery: true,
};
const info = ref<ConfigurationInfo>();
const loading = ref(true);
const busy = ref<"save" | "test">();
const loadFailed = ref(false);
const form = ref(emptyForm());

function emptyForm() {
  return {
    agent_id: "",
    callback_host: "",
    corp_id: "",
    enabled: false,
    secret: "",
  };
}

const canConfigure = computed(() => info.value?.can_configure === true);
const domains = computed(() => info.value?.domains ?? []);
const domainSelected = computed(() =>
  domains.value.includes(form.value.callback_host),
);
const canSave = computed(
  () =>
    domainSelected.value &&
    Boolean(form.value.corp_id.trim()) &&
    /^\d+$/.test(form.value.agent_id.trim()) &&
    (info.value?.config?.secret_set || Boolean(form.value.secret)),
);
const dirty = computed(() => {
  const saved = info.value?.config;
  const draft = form.value;
  return (
    !saved ||
    draft.corp_id.trim() !== saved.corp_id ||
    draft.agent_id.trim() !== saved.agent_id ||
    draft.callback_host !== saved.callback_host ||
    draft.enabled !== saved.enabled ||
    Boolean(draft.secret)
  );
});
const callbackUrl = computed(() =>
  domainSelected.value &&
  info.value?.callback_path.startsWith("/api/public/login-provider/")
    ? "https://" + form.value.callback_host + info.value.callback_path
    : "",
);

async function load(path: string) {
  if (!path) {
    loadFailed.value = true;
    loading.value = false;
    return;
  }
  try {
    const response = (await requestClient.get(
      path + "/config",
      requestOptions,
    )) as ConfigurationInfo;
    if (path !== base.value) return;
    info.value = response;
    const saved = response.config;
    form.value = {
      agent_id: saved?.agent_id ?? "",
      callback_host: saved?.callback_host ?? response.domains[0] ?? "",
      corp_id: saved?.corp_id ?? "",
      enabled: saved?.enabled ?? false,
      secret: "",
    };
    loadFailed.value = false;
  } catch {
    if (path === base.value) loadFailed.value = true;
  } finally {
    if (path === base.value) loading.value = false;
  }
}

onMounted(() => load(base.value));

async function save() {
  const path = base.value;
  if (!path || !canConfigure.value || !canSave.value || busy.value) return;
  busy.value = "save";
  const { agent_id, callback_host, corp_id, enabled, secret } = form.value;
  try {
    await requestClient.put(
      path + "/config",
      {
        agent_id: agent_id.trim(),
        callback_host,
        corp_id: corp_id.trim(),
        enabled,
        ...(secret ? { secret } : {}),
      },
      requestOptions,
    );
    if (path === base.value) {
      form.value.secret = "";
      message.success($t("shared.wecomLogin.saved"));
      await load(path);
    }
  } catch {
    if (path === base.value) message.error($t("shared.wecomLogin.saveFailed"));
  } finally {
    busy.value = undefined;
  }
}

async function testConnection() {
  const path = base.value;
  if (!path || !canConfigure.value || dirty.value || busy.value) return;
  busy.value = "test";
  try {
    const result = (await requestClient.post(
      path + "/test",
      undefined,
      requestOptions,
    )) as ConnectionTest;
    if (path !== base.value) return;
    if (result.credentials_valid) {
      message.success($t("shared.wecomLogin.credentialOk"));
    } else {
      const key =
        result.reason === "invalid_callback_domain"
          ? "invalidCallbackDomain"
          : result.reason === "untrusted_ip"
            ? "untrustedIp"
            : "credentialFail";
      message.error($t("shared.wecomLogin." + key));
    }
  } catch {
    if (path === base.value)
      message.error($t("shared.wecomLogin.credentialFail"));
  } finally {
    busy.value = undefined;
  }
}

async function copyCallbackDomain() {
  if (!domainSelected.value) return;
  try {
    await navigator.clipboard.writeText(form.value.callback_host);
    message.success($t("shared.wecomLogin.domainCopied"));
  } catch {
    message.error($t("shared.wecomLogin.copyFailed"));
  }
}
</script>

<template>
  <div class="p-4 md:p-6">
    <Card
      :title="$t('shared.wecomLogin.configured')"
      :loading="loading"
      class="max-w-2xl"
    >
      <Alert
        v-if="loadFailed"
        type="error"
        :message="$t('shared.wecomLogin.loadFailed')"
      />
      <Form v-else :disabled="!canConfigure || Boolean(busy)" layout="vertical">
        <Form.Item :label="$t('shared.wecomLogin.corpId')">
          <Input v-model:value="form.corp_id" />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.agentId')">
          <Input v-model:value="form.agent_id" inputmode="numeric" />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.secret')">
          <Input.Password
            v-model:value="form.secret"
            autocomplete="new-password"
            :placeholder="
              info?.config?.secret_set
                ? $t('shared.wecomLogin.secretKeep')
                : undefined
            "
          />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.domain')">
          <Select
            v-model:value="form.callback_host"
            :options="
              domains.map((domain) => ({ label: domain, value: domain }))
            "
          />
        </Form.Item>
        <Form.Item v-if="callbackUrl" :label="$t('shared.wecomLogin.callback')">
          <div class="flex flex-wrap items-center gap-2 break-all">
            <span>{{ callbackUrl }}</span>
            <Button size="small" @click="copyCallbackDomain">
              {{ $t("shared.wecomLogin.copyDomain") }}
            </Button>
          </div>
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.enabled')">
          <Switch v-model:checked="form.enabled" />
        </Form.Item>
        <div v-if="canConfigure" class="flex flex-wrap gap-2">
          <Button
            type="primary"
            :disabled="!canSave || !dirty"
            :loading="busy === 'save'"
            @click="save"
          >
            {{ $t("shared.wecomLogin.save") }}
          </Button>
          <Button
            v-if="info?.config"
            :disabled="dirty"
            :loading="busy === 'test'"
            @click="testConnection"
          >
            {{ $t("shared.wecomLogin.test") }}
          </Button>
        </div>
      </Form>
    </Card>
  </div>
</template>
