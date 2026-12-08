<script setup lang="ts">
import type { DomainProof } from "./domain-proof";

import {
  computed,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  watch,
} from "vue";
import {
  onBeforeRouteLeave,
  onBeforeRouteUpdate,
  RouterLink,
  useRoute,
} from "vue-router";

import { $t, getPluginHostEndpoint, requestClient } from "@novus/plugin-shared";
import {
  Alert,
  Button,
  Card,
  Form,
  Input,
  message,
  Modal,
  Select,
  Switch,
} from "ant-design-vue";

import {
  configRequestOptions,
  connectionMessage,
  requestFailure,
} from "./config-request";
import { readPublishedDomainProof } from "./domain-proof";
import DomainProofUpload from "./DomainProofUpload.vue";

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
  domain_proofs?: DomainProof[];
  domains: string[];
  read_only_reason?: null | string;
}

interface ConnectionTest {
  credentials_valid: boolean;
  reason?: string | null;
}

const route = useRoute();
const endpoint = computed(() => {
  const side = getPluginHostEndpoint(route.path);
  const path = route.path.replace(/\/+$/u, "");
  if (side === "admin" && path === "/admin/system/configs") return side;
  if (side === "tenant" && path === "/tenant/system-mgmt/configs") return side;
  // Preserve the slot used by an older host during a rolling release.
  return (side === "admin" || side === "tenant") &&
    path === `/${side}/plugins/wecom-admin-login`
    ? side
    : null;
});
const base = computed(() =>
  endpoint.value ? `/${endpoint.value}/login-provider` : "",
);
const requestOptions = configRequestOptions();
const info = ref<ConfigurationInfo>();
const loading = ref(true);
const busy = ref<"save" | "test">();
const proofUploading = ref(false);
const requestBusy = computed(() => Boolean(busy.value) || proofUploading.value);
const loadError = ref<string>();
const feedback = ref<{ key: string; type: "error" | "success" }>();
const form = ref(editableForm());
let active = true;
let pendingSave: Promise<void> | undefined;
let discardDecision: Promise<boolean> | undefined;
let cancelDiscard: (() => void) | undefined;

function editableForm(data?: ConfigurationInfo) {
  const saved = data?.config;
  return {
    agent_id: saved?.agent_id ?? "",
    callback_host: saved?.callback_host ?? data?.domains[0] ?? "",
    corp_id: saved?.corp_id ?? "",
    enabled: saved?.enabled ?? false,
    secret: "",
  };
}

const canView = computed(() => Boolean(info.value));
const impersonated = computed(
  () => info.value?.read_only_reason === "platform_impersonation",
);
const canConfigure = computed(
  () => !impersonated.value && info.value?.can_configure === true,
);
const secretStatus = computed(() =>
  $t(
    info.value?.config?.secret_set
      ? "plugin.wecom-admin-login.config.secretConfigured"
      : "plugin.wecom-admin-login.config.secretMissing",
  ),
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
const domainProof = computed(() => {
  const proofs = info.value?.domain_proofs;
  if (!domainSelected.value || !Array.isArray(proofs)) return undefined;
  return readPublishedDomainProof(
    proofs.find((proof) => proof?.host === form.value.callback_host),
    form.value.callback_host,
  );
});
const canSave = computed(
  () =>
    domainSelected.value &&
    Boolean(form.value.corp_id.trim()) &&
    /^\d+$/.test(form.value.agent_id.trim()) &&
    (!identityChanged.value || hasReplacementSecret.value) &&
    (info.value?.config?.secret_set || hasReplacementSecret.value),
);
const dirty = computed(() => {
  const saved = editableForm(info.value);
  const draft = form.value;
  return (
    draft.corp_id.trim() !== saved.corp_id ||
    draft.agent_id.trim() !== saved.agent_id ||
    draft.callback_host !== saved.callback_host ||
    draft.enabled !== saved.enabled ||
    hasReplacementSecret.value
  );
});
const hasUnsavedEdits = computed(
  () => canView.value && canConfigure.value && dirty.value,
);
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
    !impersonated.value &&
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
    form.value = editableForm(response);
    loadError.value = undefined;
  } catch (error) {
    if (active && path === base.value) {
      info.value = undefined;
      loadError.value = requestFailure(error, "loadFailed");
    }
  } finally {
    if (active && path === base.value) loading.value = false;
  }
}

onMounted(() => {
  void load(base.value);
});

onBeforeUnmount(() => {
  active = false;
  cancelDiscard?.();
  form.value.secret = "";
});

onDeactivated(() => {
  cancelDiscard?.();
  form.value = editableForm(info.value);
  feedback.value = undefined;
});

function retryLoad() {
  if (loading.value || requestBusy.value) return;
  feedback.value = undefined;
  loading.value = true;
  void load(base.value);
}

function save() {
  const path = base.value;
  if (!path || !canConfigure.value || !canSave.value || requestBusy.value)
    return;
  pendingSave = saveConfig(path).finally(() => {
    pendingSave = undefined;
  });
}

async function saveConfig(path: string) {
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
      feedback.value = {
        key: requestFailure(error, "saveFailed"),
        type: "error",
      };
  } finally {
    busy.value = undefined;
  }
}

async function testConnection() {
  const path = base.value;
  if (!path || !canConfigure.value || dirty.value || requestBusy.value) return;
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
      : {
          key: connectionMessage(result.reason, "credentialFail"),
          type: "error",
        };
  } catch (error) {
    if (active && path === base.value)
      feedback.value = {
        key: requestFailure(error, "credentialFail"),
        type: "error",
      };
  } finally {
    busy.value = undefined;
  }
}

function applyDomainProof(proof: DomainProof) {
  const config = info.value;
  if (!active || !config || form.value.callback_host !== proof.host) return;
  const proofs = Array.isArray(config.domain_proofs)
    ? config.domain_proofs
    : [];
  config.domain_proofs = [
    ...proofs.filter((existing) => existing?.host !== proof.host),
    proof,
  ];
}

function confirmDiscardDraft() {
  if (!hasUnsavedEdits.value) return true;
  if (discardDecision) return discardDecision;
  discardDecision = new Promise<boolean>((resolve) => {
    function finish(confirmed: boolean) {
      discardDecision = undefined;
      cancelDiscard = undefined;
      resolve(confirmed);
    }

    const dialog = Modal.confirm({
      title: $t("shared.config.page.unsaved_title"),
      content: $t("shared.config.page.unsaved_content"),
      okText: $t("shared.common.confirm"),
      cancelText: $t("shared.common.cancel"),
      autoFocusButton: "cancel",
      onCancel: () => finish(false),
      onOk: () => finish(true),
    });
    cancelDiscard = () => {
      dialog.destroy();
      finish(false);
    };
  });
  return discardDecision;
}

async function confirmLeave() {
  if (pendingSave) await pendingSave;
  return confirmDiscardDraft();
}

onBeforeRouteLeave(confirmLeave);
onBeforeRouteUpdate(
  (to, from) =>
    (to.query.group === from.query.group && to.query.tab === from.query.tab) ||
    confirmLeave(),
);

function warnBeforeUnload(event: BeforeUnloadEvent) {
  event.preventDefault();
  event.returnValue = "";
}

watch(hasUnsavedEdits, (unsaved, _previous, onCleanup) => {
  if (!unsaved) return;
  window.addEventListener("beforeunload", warnBeforeUnload);
  onCleanup(() => window.removeEventListener("beforeunload", warnBeforeUnload));
});

async function copyCallbackDomain() {
  if (!domainSelected.value) return;
  try {
    await navigator.clipboard.writeText(form.value.callback_host);
    message.success($t("plugin.wecom-admin-login.config.domainCopied"));
  } catch {
    message.error($t("plugin.wecom-admin-login.config.copyFailed"));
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
        v-if="impersonated"
        class="mb-4"
        type="info"
        show-icon
        :message="$t('plugin.wecom-admin-login.config.impersonationReadOnly')"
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
          <li>
            {{ $t("plugin.wecom-admin-login.config.setupGetCredentials") }}
          </li>
          <li>
            {{ $t("plugin.wecom-admin-login.config.setupAppVisibility") }}
          </li>
          <li>
            {{ $t("plugin.wecom-admin-login.config.setupCallbackDomain") }}
          </li>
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
        v-else-if="info"
        :disabled="!canConfigure || requestBusy"
        :model="form"
        layout="vertical"
      >
        <Form.Item
          :extra="
            impersonated
              ? undefined
              : $t('plugin.wecom-admin-login.config.findCorpId')
          "
          :label="$t('plugin.wecom-admin-login.config.corpId')"
          name="corp_id"
        >
          <Input v-model:value="form.corp_id" />
        </Form.Item>
        <Form.Item
          :extra="
            impersonated
              ? undefined
              : $t('plugin.wecom-admin-login.config.findAgentId')
          "
          :label="$t('plugin.wecom-admin-login.config.agentId')"
          name="agent_id"
        >
          <Input v-model:value="form.agent_id" inputmode="numeric" />
        </Form.Item>
        <Form.Item
          v-if="!impersonated"
          :extra="
            identityChanged
              ? $t('plugin.wecom-admin-login.config.secretForNewIdentity')
              : $t('plugin.wecom-admin-login.config.findSecret')
          "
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
          <div v-if="info?.config" class="mt-1 text-xs text-gray-500">
            {{ secretStatus }}
          </div>
        </Form.Item>
        <Form.Item v-else :label="$t('plugin.wecom-admin-login.config.secret')">
          <span>{{ secretStatus }}</span>
        </Form.Item>
        <Form.Item
          :extra="
            domains.length === 0
              ? $t('plugin.wecom-admin-login.config.noDomain')
              : undefined
          "
          :label="$t('plugin.wecom-admin-login.config.domain')"
          name="callback_host"
        >
          <Select
            v-model:value="form.callback_host"
            :disabled="domains.length === 0 || !canConfigure || requestBusy"
            :options="
              domains.map((domain) => ({ label: domain, value: domain }))
            "
          />
        </Form.Item>
        <Form.Item
          v-if="callbackUrl"
          :label="$t('plugin.wecom-admin-login.config.callback')"
        >
          <div class="flex flex-wrap items-center gap-2 break-all">
            <span>{{ callbackUrl }}</span>
            <Button
              size="small"
              html-type="button"
              :disabled="false"
              @click="copyCallbackDomain"
            >
              {{ $t("plugin.wecom-admin-login.config.copyDomain") }}
            </Button>
          </div>
        </Form.Item>
        <DomainProofUpload
          v-if="endpoint && domainSelected && (canConfigure || domainProof)"
          :key="`${endpoint}:${form.callback_host}`"
          :can-configure="canConfigure"
          :disabled="Boolean(busy)"
          :host="form.callback_host"
          :proof="domainProof"
          :side="endpoint"
          @published="applyDomainProof"
          @uploading="proofUploading = $event"
        />
        <Form.Item
          :label="$t('plugin.wecom-admin-login.config.enabled')"
          name="enabled"
        >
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
