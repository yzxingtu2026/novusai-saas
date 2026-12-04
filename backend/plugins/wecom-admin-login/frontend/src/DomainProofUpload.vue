<script setup lang="ts">
import type { DomainProof } from "./domain-proof";

import { computed, onBeforeUnmount, ref } from "vue";

import { $t, requestClient } from "@novus/plugin-shared";
import { Alert, Button, Form, Upload } from "ant-design-vue";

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
const pending = ref(false);
const errorKey = ref<string>();
const blocked = computed(() => props.disabled || pending.value);
let active = true;

function setPending(value: boolean) {
  pending.value = value;
  emit("uploading", value);
}

onBeforeUnmount(() => {
  active = false;
  if (pending.value) setPending(false);
});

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

function beforeUpload(file: File) {
  void upload(file);
  return false;
}
</script>

<template>
  <Form.Item :label="$t('plugin.wecom-admin-login.config.domainProof')">
    <template v-if="canConfigure">
      <p class="mb-2 text-sm text-muted-foreground">
        {{ $t("plugin.wecom-admin-login.config.domainProofHelp") }}
      </p>
      <Upload
        accept=".txt,text/plain"
        :before-upload="beforeUpload"
        :disabled="blocked"
        :show-upload-list="false"
      >
        <Button html-type="button" :disabled="blocked" :loading="pending">
          {{
            $t(
              proof
                ? "plugin.wecom-admin-login.config.replaceDomainProof"
                : "plugin.wecom-admin-login.config.uploadDomainProof",
            )
          }}
        </Button>
      </Upload>
    </template>
    <Alert
      v-if="errorKey"
      class="mt-2"
      type="error"
      show-icon
      :message="$t(`plugin.wecom-admin-login.config.${errorKey}`)"
    />
    <Alert
      v-if="proof"
      class="mt-2"
      type="info"
      show-icon
      :message="$t('plugin.wecom-admin-login.config.domainProofPublished')"
    >
      <template #description>
        <a
          class="break-all text-primary underline"
          :href="proof.url"
          target="_blank"
          rel="noopener noreferrer"
        >
          {{ proof.filename }}
        </a>
        <p class="mt-2 break-words text-sm text-muted-foreground">
          {{ $t("plugin.wecom-admin-login.config.domainProofNextStep") }}
        </p>
      </template>
    </Alert>
  </Form.Item>
</template>
