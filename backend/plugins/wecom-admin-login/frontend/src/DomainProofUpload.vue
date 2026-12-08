<script setup lang="ts">
import type { DomainProof } from "./domain-proof";

import { computed, onBeforeUnmount, ref, useId } from "vue";

import { $t, IconifyIcon, requestClient } from "@novus/plugin-shared";
import { Alert, Button, Form, Tag } from "ant-design-vue";

import { configRequestOptions, requestFailure } from "./config-request";
import { isOwnershipProofFile, readPublishedDomainProof } from "./domain-proof";

const props = defineProps<{
  canConfigure: boolean;
  disabled: boolean;
  host: string;
  proof?: DomainProof;
  side: "admin" | "tenant";
}>();

const emit = defineEmits<{
  published: [proof: DomainProof];
  uploading: [uploading: boolean];
}>();

const requestOptions = configRequestOptions();
const guideId = useId();
const fileInput = ref<HTMLInputElement>();
const uploadButton = ref<{ $el?: HTMLElement } | HTMLElement>();
const pending = ref(false);
const errorKey = ref<string>();
const blocked = computed(() => props.disabled || pending.value);
const actionLabel = computed(() => {
  if (pending.value) return "domainProofUploading";
  return props.proof ? "replaceDomainProof" : "uploadDomainProof";
});
let active = true;

function setPending(value: boolean) {
  pending.value = value;
  emit("uploading", value);
}

onBeforeUnmount(() => {
  active = false;
  if (pending.value) setPending(false);
});

function openFilePicker() {
  if (!active || !props.canConfigure || blocked.value) return;
  fileInput.value?.click();
}

function chooseFile(event: Event) {
  const input = event.currentTarget;
  if (!(input instanceof HTMLInputElement)) return;
  const file = input.files?.item(0);
  input.value = "";
  restoreButtonFocus();
  if (file) void upload(file);
}

function restoreButtonFocus() {
  if (!active || !props.canConfigure || blocked.value) return;
  const button = uploadButton.value;
  const element = button instanceof HTMLElement ? button : button?.$el;
  if (
    element instanceof HTMLElement &&
    element.isConnected &&
    (document.activeElement === document.body ||
      document.activeElement === fileInput.value)
  ) {
    element.focus();
  }
}

async function upload(file: File) {
  if (!props.canConfigure || blocked.value) return;
  errorKey.value = undefined;
  if (!isOwnershipProofFile(file)) {
    errorKey.value = "invalidProofFile";
    return;
  }

  const { host, side } = props;
  const isCurrent = () =>
    active && props.canConfigure && props.host === host && props.side === side;
  setPending(true);
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (!isCurrent()) return;
    const result = await requestClient.put(
      `/${side}/login-provider/domain-proof`,
      {
        host,
        filename: file.name,
        content_base64: window.btoa(String.fromCharCode(...bytes)),
      },
      requestOptions,
    );
    if (!isCurrent()) return;
    const published = readPublishedDomainProof(result, host);
    if (published?.filename !== file.name) {
      errorKey.value = "proofUploadFailed";
      return;
    }
    emit("published", published);
  } catch (cause) {
    if (isCurrent()) {
      const key = requestFailure(cause, "proofUploadFailed");
      errorKey.value =
        key === "invalidCallbackDomain" ? "invalidProofDomain" : key;
    }
  } finally {
    if (active) setPending(false);
  }
}
</script>

<template>
  <Form.Item :label="$t('plugin.wecom-admin-login.config.domainProof')">
    <div class="wecom-domain-proof" :aria-busy="pending">
      <div class="wecom-domain-proof__body">
        <div class="wecom-domain-proof__icon" aria-hidden="true">
          <IconifyIcon icon="lucide:file-text" />
        </div>
        <div class="wecom-domain-proof__details">
          <div class="wecom-domain-proof__title">
            <template v-if="proof">
              <a
                class="wecom-domain-proof__filename"
                :href="proof.url"
                target="_blank"
                rel="noopener noreferrer"
              >
                {{ proof.filename }}
              </a>
              <Tag color="success">
                {{
                  $t(
                    "plugin.wecom-admin-login.config.domainProofStatusPublished",
                  )
                }}
              </Tag>
            </template>
            <span v-else>
              {{ $t("plugin.wecom-admin-login.config.domainProofStatusEmpty") }}
            </span>
          </div>
          <p
            v-if="canConfigure"
            :id="guideId"
            class="wecom-domain-proof__guide"
          >
            {{
              $t(
                proof
                  ? "plugin.wecom-admin-login.config.domainProofPublished"
                  : "plugin.wecom-admin-login.config.domainProofHelp",
              )
            }}
          </p>
        </div>
      </div>
      <template v-if="canConfigure">
        <input
          ref="fileInput"
          class="wecom-domain-proof__input"
          type="file"
          hidden
          accept=".txt,text/plain"
          :disabled="blocked"
          @change="chooseFile"
          @cancel="restoreButtonFocus"
        />
        <Button
          ref="uploadButton"
          html-type="button"
          :aria-describedby="guideId"
          :aria-disabled="blocked || undefined"
          :disabled="disabled"
          :loading="pending"
          @click="openFilePicker"
        >
          <template v-if="!pending" #icon>
            <IconifyIcon aria-hidden="true" icon="lucide:upload" />
          </template>
          {{ $t(`plugin.wecom-admin-login.config.${actionLabel}`) }}
        </Button>
      </template>
    </div>
    <Alert
      v-if="errorKey"
      class="wecom-domain-proof__error"
      type="error"
      show-icon
      :message="$t(`plugin.wecom-admin-login.config.${errorKey}`)"
    />
  </Form.Item>
</template>

<style>
.wecom-domain-proof {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 0.875rem;
  border: 1px solid hsl(var(--border, 215 25% 90%));
  border-radius: 0.5rem;
  background: hsl(var(--muted, 210 40% 96%) / 45%);
}

.wecom-domain-proof__body {
  display: flex;
  flex: 1 1 16rem;
  align-items: flex-start;
  gap: 0.75rem;
  min-width: 0;
}

.wecom-domain-proof__icon {
  display: grid;
  flex: 0 0 2.25rem;
  width: 2.25rem;
  height: 2.25rem;
  place-items: center;
  border-radius: 0.5rem;
  background: hsl(var(--primary, 221 83% 53%) / 10%);
  color: hsl(var(--primary, 221 83% 53%));
  font-size: 1.125rem;
}

.wecom-domain-proof__details {
  min-width: 0;
}

.wecom-domain-proof__title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.5rem;
  font-weight: 600;
}

.wecom-domain-proof__filename {
  color: hsl(var(--primary, 221 83% 53%));
  overflow-wrap: anywhere;
  text-decoration: underline;
  text-underline-offset: 0.15em;
}

.wecom-domain-proof__guide {
  margin: 0.25rem 0 0;
  color: hsl(var(--muted-foreground, 215 16% 40%));
  font-size: 0.8125rem;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.wecom-domain-proof .wecom-domain-proof__input[hidden] {
  display: none;
}

.wecom-domain-proof__error {
  margin-top: 0.5rem;
}
</style>
