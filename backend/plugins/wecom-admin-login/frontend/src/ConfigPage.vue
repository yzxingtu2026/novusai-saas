<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { RouterLink, useRoute } from "vue-router";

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
  domain_proofs: { filename: string; host: string; url: string }[];
}

interface ConnectionTest {
  credentials_valid: boolean;
  reason?: string | null;
}

const route = useRoute();
const endpoint = computed(() => {
  const side = getPluginHostEndpoint(route.path);
  const path = route.path.replace(/\/+$/u, "");
  if (side === "tenant" && path === "/tenant/system-mgmt/configs") return side;
  return (side === "admin" || side === "tenant") &&
    path === `/${side}/plugins/wecom-admin-login`
    ? side
    : null;
});
const base = computed(() =>
  endpoint.value ? `/${endpoint.value}/login-provider` : "",
);
const requestOptions = {
  baseURL: window.location.origin,
  showCodeMessage: false,
  showErrorMessage: false,
  skipAuthRecovery: true,
};
const info = ref<ConfigurationInfo>();
const loading = ref(true);
const busy = ref<"save" | "test" | "proof">();
const proofFile = ref<File>();
const loadError = ref<string>();
const feedback = ref<{ key: string; type: "error" | "success" }>();
const form = ref(emptyForm());
let active = true;

function connectionMessage(reason: unknown, fallback: string) {
  switch (reason) {
    case "config_conflict":
      return "configConflict";
    case "invalid_application":
      return "invalidApplication";
    case "invalid_callback_domain":
      return "invalidCallbackDomain";
    case "invalid_credentials":
      return "invalidCredentials";
    case "secret_required":
      return "secretForNewIdentity";
    case "untrusted_ip":
      return "untrustedIp";
    default:
      return fallback;
  }
}

function requestFailure(cause: unknown, fallback: string) {
  const response =
    typeof cause === "object" && cause !== null && "response" in cause
      ? (cause.response as
          | { data?: { data?: { reason?: unknown } }; status?: number }
          | undefined)
      : undefined;
  switch (response?.status) {
    case 401:
      return "signInRequired";
    case 403:
      return "permissionDenied";
    case 429:
      return "retryLater";
    default:
      return connectionMessage(response?.data?.data?.reason, fallback);
  }
}

function hasConfigAccess(side: "admin" | "tenant") {
  const shared = (window as unknown as {
    NovusPluginShared?: { hasAccessByCodes?: (codes: string[]) => boolean };
  }).NovusPluginShared;
  if (typeof shared?.hasAccessByCodes !== "function") return false;

  const resource =
    side === "admin" ? "wecom_login_config" : "wecom_login_config_tenant";
  const prefix = `plugin.wecom-admin-login.${resource}`;
  return shared.hasAccessByCodes([`${prefix}:view`, `${prefix}:configure`]);
}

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
const canView = computed(() =>
  endpoint.value ? hasConfigAccess(endpoint.value) : false,
);
const domains = computed(() => info.value?.domains ?? []);
const identityChanged = computed(() => {
  const saved = info.value?.config;
  return Boolean(
    saved &&
      (form.value.corp_id.trim() !== saved.corp_id ||
        form.value.agent_id.trim() !== saved.agent_id),
  );
});
const hasReplacementSecret = computed(() => Boolean(form.value.secret.trim()));
const domainSelected = computed(() =>
  domains.value.includes(form.value.callback_host),
);
const canSave = computed(
  () =>
    domainSelected.value &&
    Boolean(form.value.corp_id.trim()) &&
    /^\d+$/.test(form.value.agent_id.trim()) &&
    (!identityChanged.value || hasReplacementSecret.value) &&
    (info.value?.config?.secret_set || hasReplacementSecret.value),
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
    hasReplacementSecret.value
  );
});
const callbackUrl = computed(() => {
  const path = info.value?.callback_path;
  if (!domainSelected.value || !path || !endpoint.value) return "";

  const expectedPath = `/api/public/login-provider/${endpoint.value}/callback`;
  try {
    const callback = new URL(path, window.location.origin);
    return callback.pathname === expectedPath
      ? `https://${form.value.callback_host}${expectedPath}`
      : "";
  } catch {
    return "";
  }
});
const showProfileLink = computed(
  () =>
    info.value?.config?.enabled === true &&
    info.value.config.callback_host === window.location.hostname,
);

async function load(path: string) {
  if (!path) {
    loadError.value = "loadFailed";
    loading.value = false;
    return;
  }
  try {
    const response = (await requestClient.get(
      path + "/config",
      requestOptions,
    )) as ConfigurationInfo;
    if (!active || path !== base.value) return;
    info.value = response;
    const saved = response.config;
    form.value = {
      agent_id: saved?.agent_id ?? "",
      callback_host: saved?.callback_host ?? response.domains[0] ?? "",
      corp_id: saved?.corp_id ?? "",
      enabled: saved?.enabled ?? false,
      secret: "",
    };
    loadError.value = undefined;
  } catch (error) {
    if (active && path === base.value)
      loadError.value = requestFailure(error, "loadFailed");
  } finally {
    if (active && path === base.value) loading.value = false;
  }
}

onMounted(() => {
  if (!canView.value) {
    loading.value = false;
    return;
  }
  void load(base.value);
});

onBeforeUnmount(() => {
  active = false;
  form.value.secret = "";
});

function retryLoad() {
  if (!canView.value || loading.value) return;
  feedback.value = undefined;
  loading.value = true;
  void load(base.value);
}

async function save() {
  const path = base.value;
  if (!path || !canConfigure.value || !canSave.value || busy.value) return;
  busy.value = "save";
  feedback.value = undefined;
  const { agent_id, callback_host, corp_id, enabled, secret } = form.value;
  try {
    await requestClient.put(
      path + "/config",
      {
        agent_id: agent_id.trim(),
        callback_host,
        corp_id: corp_id.trim(),
        enabled,
        ...(hasReplacementSecret.value ? { secret } : {}),
      },
      requestOptions,
    );
    if (active && path === base.value) {
      form.value.secret = "";
      feedback.value = { key: "saved", type: "success" };
      await load(path);
    }
  } catch (error) {
    if (active && path === base.value)
      feedback.value = { key: requestFailure(error, "saveFailed"), type: "error" };
  } finally {
    busy.value = undefined;
  }
}

async function testConnection() {
  const path = base.value;
  if (!path || !canConfigure.value || dirty.value || busy.value) return;
  busy.value = "test";
  feedback.value = undefined;
  try {
    const result = (await requestClient.post(
      path + "/test",
      undefined,
      requestOptions,
    )) as ConnectionTest;
    if (!active || path !== base.value) return;
    feedback.value = result.credentials_valid
      ? { key: "credentialOk", type: "success" }
      : { key: connectionMessage(result.reason, "credentialFail"), type: "error" };
  } catch (error) {
    if (active && path === base.value)
      feedback.value = { key: requestFailure(error, "credentialFail"), type: "error" };
  } finally {
    busy.value = undefined;
  }
}

async function copyCallbackDomain() {
  if (!domainSelected.value) return;
  try {
    await navigator.clipboard.writeText(form.value.callback_host);
    message.success($t("plugin.wecom-admin-login.config.domainCopied"));
  } catch {
    message.error($t("plugin.wecom-admin-login.config.copyFailed"));
  }
}

function selectProofFile(event: Event) {
  proofFile.value = (event.target as HTMLInputElement).files?.[0];
}

async function uploadProof() {
  const path = base.value;
  const file = proofFile.value;
  const host = form.value.callback_host;
  if (!path || !file || !host || !canConfigure.value || busy.value) return;
  busy.value = "proof";
  feedback.value = undefined;
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());
    const binary = Array.from(bytes, (byte) => String.fromCharCode(byte)).join("");
    await requestClient.put(
      path + "/domain-proof",
      { host, filename: file.name, content_base64: btoa(binary) },
      requestOptions,
    );
    proofFile.value = undefined;
    if (active && path === base.value) {
      feedback.value = { key: "proofUploaded", type: "success" };
      await load(path);
    }
  } catch (error) {
    if (active && path === base.value)
      feedback.value = {
        key: requestFailure(error, "proofUploadFailed"),
        type: "error",
      };
  } finally {
    busy.value = undefined;
  }
}
</script>

<template>
  <div class="p-4 md:p-6">
    <Card
      :title="$t('plugin.wecom-admin-login.config.configured')"
      :loading="loading"
      class="max-w-2xl"
    >
      <Alert
        v-if="!canView"
        type="error"
        :message="$t('plugin.wecom-admin-login.config.permissionDenied')"
      />
      <section v-else-if="info" class="mb-6 rounded-md border p-4">
        <h2 class="mb-2 text-base font-semibold">
          {{ $t("plugin.wecom-admin-login.config.setupTitle") }}
        </h2>
        <div class="mb-3 flex flex-wrap gap-x-4 gap-y-1">
          <a
            class="text-primary underline"
            href="https://work.weixin.qq.com/wework_admin"
            rel="noopener noreferrer"
            target="_blank"
          >
            {{ $t("plugin.wecom-admin-login.config.openWeComAdmin") }}
          </a>
          <a
            class="text-primary underline"
            href="https://developer.work.weixin.qq.com/document/path/98151"
            rel="noopener noreferrer"
            target="_blank"
          >
            {{ $t("plugin.wecom-admin-login.config.openWeComDocs") }}
          </a>
        </div>
        <ol class="list-decimal space-y-2 pl-5 leading-relaxed">
          <li>{{ $t("plugin.wecom-admin-login.config.setupGetCredentials") }}</li>
          <li>{{ $t("plugin.wecom-admin-login.config.setupAppVisibility") }}</li>
          <li>{{ $t("plugin.wecom-admin-login.config.setupCallbackDomain") }}</li>
          <li>{{ $t("plugin.wecom-admin-login.config.setupTrustedIp") }}</li>
          <li>{{ $t("plugin.wecom-admin-login.config.setupTestAndBind") }}</li>
        </ol>
      </section>
      <Alert
        v-if="loadError"
        type="error"
        show-icon
        :message="$t(`plugin.wecom-admin-login.config.${loadError}`)"
      >
        <template v-if="loadError === 'loadFailed'" #action>
          <Button size="small" @click="retryLoad">
            {{ $t("plugin.wecom-admin-login.config.retry") }}
          </Button>
        </template>
      </Alert>
      <Form
        v-else-if="canView"
        :disabled="!canConfigure || Boolean(busy)"
        :model="form"
        layout="vertical"
      >
        <Form.Item
          :extra="$t('plugin.wecom-admin-login.config.findCorpId')"
          :label="$t('plugin.wecom-admin-login.config.corpId')"
          name="corp_id"
        >
          <Input v-model:value="form.corp_id" />
        </Form.Item>
        <Form.Item
          :extra="$t('plugin.wecom-admin-login.config.findAgentId')"
          :label="$t('plugin.wecom-admin-login.config.agentId')"
          name="agent_id"
        >
          <Input v-model:value="form.agent_id" inputmode="numeric" />
        </Form.Item>
        <Form.Item
          :extra="identityChanged ? $t('plugin.wecom-admin-login.config.secretForNewIdentity') : $t('plugin.wecom-admin-login.config.findSecret')"
          :label="$t('plugin.wecom-admin-login.config.secret')"
          name="secret"
        >
          <Input.Password
            v-model:value="form.secret"
            autocomplete="new-password"
            :placeholder="
              info?.config?.secret_set
                ? $t('plugin.wecom-admin-login.config.secretKeep')
                : undefined
            "
          />
        </Form.Item>
        <Form.Item
          :extra="
            domains.length === 0 ? $t('plugin.wecom-admin-login.config.noDomain') : undefined
          "
          :label="$t('plugin.wecom-admin-login.config.domain')"
          name="callback_host"
        >
          <Select
            v-model:value="form.callback_host"
            :disabled="domains.length === 0 || !canConfigure || Boolean(busy)"
            :options="
              domains.map((domain) => ({ label: domain, value: domain }))
            "
          />
        </Form.Item>
        <Form.Item v-if="callbackUrl" :label="$t('plugin.wecom-admin-login.config.callback')">
          <div class="flex flex-wrap items-center gap-2 break-all">
            <span>{{ callbackUrl }}</span>
            <Button size="small" @click="copyCallbackDomain">
              {{ $t("plugin.wecom-admin-login.config.copyDomain") }}
            </Button>
          </div>
        </Form.Item>
        <Form.Item :label="$t('plugin.wecom-admin-login.config.domainProof')">
          <div class="flex flex-wrap items-center gap-2">
            <input
              class="max-w-full"
              accept=".txt,text/plain"
              type="file"
              :disabled="!canConfigure || Boolean(busy) || domains.length === 0"
              @change="selectProofFile"
            />
            <Button
              v-if="canConfigure"
              :disabled="!proofFile || !domainSelected || Boolean(busy)"
              :loading="busy === 'proof'"
              @click="uploadProof"
            >
              {{ $t("plugin.wecom-admin-login.config.uploadProof") }}
            </Button>
          </div>
          <ul v-if="info.domain_proofs.length" class="mt-2 space-y-1">
            <li v-for="proof in info.domain_proofs" :key="proof.host" class="break-all">
              <span>{{ proof.host }} · {{ proof.filename }} </span>
              <a :href="proof.url" rel="noopener noreferrer" target="_blank">
                {{ $t("plugin.wecom-admin-login.config.openProof") }}
              </a>
            </li>
          </ul>
          <div v-else class="mt-1 text-secondary">
            {{ $t("plugin.wecom-admin-login.config.noDomainProof") }}
          </div>
        </Form.Item>
        <Form.Item :label="$t('plugin.wecom-admin-login.config.enabled')" name="enabled">
          <Switch v-model:checked="form.enabled" />
        </Form.Item>
        <div v-if="canConfigure" class="flex flex-wrap gap-2">
          <Button
            type="primary"
            :disabled="!canSave || !dirty"
            :loading="busy === 'save'"
            @click="save"
          >
            {{ $t("plugin.wecom-admin-login.config.save") }}
          </Button>
          <Button
            v-if="info?.config"
            :disabled="dirty"
            :loading="busy === 'test'"
            @click="testConnection"
          >
            {{ $t("plugin.wecom-admin-login.config.test") }}
          </Button>
        </div>
        <Alert
          v-if="feedback"
          class="mt-4"
          :type="feedback.type"
          show-icon
          :message="$t(`plugin.wecom-admin-login.config.${feedback.key}`)"
        >
          <template v-if="feedback.key === 'configConflict'" #action>
            <Button size="small" @click="retryLoad">
              {{ $t("plugin.wecom-admin-login.config.reloadConfiguration") }}
            </Button>
          </template>
        </Alert>
      </Form>
      <RouterLink
        v-if="showProfileLink && endpoint && !loadError"
        class="mt-4 inline-flex min-h-8 items-center text-primary underline"
        :to="`/${endpoint}/profile?tab=password`"
      >
        {{ $t("plugin.wecom-admin-login.config.openPersonalSecurity") }}
      </RouterLink>
    </Card>
  </div>
</template>
