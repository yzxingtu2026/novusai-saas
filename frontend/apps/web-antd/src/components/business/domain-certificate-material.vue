<script setup lang="ts">
import type { SslPublicCertificateInfo } from '#/types/domain';

import {
  computed,
  onActivated,
  onDeactivated,
  onMounted,
  onScopeDispose,
  ref,
  watch,
} from 'vue';

import { Button, Input, message } from 'ant-design-vue';

import { $t } from '#/locales';
import { copyToClipboard } from '#/utils/common';

const props = defineProps<{
  certificateId?: number;
  disabled?: boolean;
  hostManaged: boolean;
  loadPublicCertificate: () => Promise<SslPublicCertificateInfo>;
  publicCertificateAvailable: boolean;
  requestManagedPrivateKey?: (
    fingerprint: string,
    password: string,
    signal: AbortSignal,
  ) => Promise<{ private_key: string }>;
  requestPrivateKey: (
    certificateId: number,
    password: string,
    signal: AbortSignal,
  ) => Promise<{ private_key: string }>;
}>();

const PRIVATE_KEY_VISIBLE_MS = 30_000;
const publicCertificate = ref('');
const publicBusy = ref(false);
const publicLoadFailed = ref(false);
const managedPrivateKeyFingerprint = ref<string>();
const privateKey = ref('');
const passwordForm = ref<HTMLFormElement>();
const passwordDraft = ref('');
const confirming = ref(false);
const privateBusy = ref(false);
let publicVersion = 0;
let privateVersion = 0;
let privateRequest: AbortController | undefined;
let clearTimer: ReturnType<typeof setTimeout> | undefined;

const loadPrivateKey = computed(() => {
  if (props.hostManaged) {
    const fingerprint = managedPrivateKeyFingerprint.value;
    const requestManagedKey = props.requestManagedPrivateKey;
    return fingerprint && requestManagedKey
      ? (password: string, signal: AbortSignal) =>
          requestManagedKey(fingerprint, password, signal)
      : undefined;
  }
  const certificateId = props.certificateId;
  return certificateId
    ? (password: string, signal: AbortSignal) =>
        props.requestPrivateKey(certificateId, password, signal)
    : undefined;
});
const privateHint = computed(() => {
  if (loadPrivateKey.value)
    return 'shared.domain.certificateMaterial.privateHint';
  if (!props.hostManaged)
    return 'shared.domain.certificateMaterial.privateUnavailable';
  return props.requestManagedPrivateKey
    ? 'shared.domain.certificateMaterial.privateManaged'
    : 'shared.domain.certificateMaterial.privateManagedTenant';
});

function hidePrivateKey() {
  privateVersion++;
  privateRequest?.abort();
  privateRequest = undefined;
  clearTimeout(clearTimer);
  clearTimer = undefined;
  passwordForm.value?.reset();
  passwordDraft.value = '';
  privateKey.value = '';
  confirming.value = false;
  privateBusy.value = false;
}

function clear() {
  publicVersion++;
  publicCertificate.value = '';
  publicBusy.value = false;
  publicLoadFailed.value = false;
  managedPrivateKeyFingerprint.value = undefined;
  hidePrivateKey();
}

function onVisibilityChange() {
  if (document.hidden) hidePrivateKey();
}

watch(
  () => [
    props.certificateId,
    props.hostManaged,
    props.publicCertificateAvailable,
  ],
  clear,
  { flush: 'sync' },
);
watch(loadPrivateKey, hidePrivateKey, { flush: 'sync' });
onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange);
  window.addEventListener('pagehide', hidePrivateKey);
  void readPublicCertificate();
});
onActivated(() => {
  if (!publicLoadFailed.value) void readPublicCertificate();
});
onDeactivated(clear);
onScopeDispose(() => {
  document.removeEventListener('visibilitychange', onVisibilityChange);
  window.removeEventListener('pagehide', hidePrivateKey);
  clear();
});

watch(
  () => [
    props.certificateId,
    props.hostManaged,
    props.publicCertificateAvailable,
    props.disabled,
  ],
  () => {
    if (!publicLoadFailed.value) void readPublicCertificate();
  },
  { flush: 'post' },
);

async function readPublicCertificate() {
  if (
    props.disabled ||
    !props.publicCertificateAvailable ||
    publicBusy.value ||
    publicCertificate.value
  )
    return;
  const owner = ++publicVersion;
  publicBusy.value = true;
  publicLoadFailed.value = false;
  try {
    const { certificate, managed_private_key_fingerprint: fingerprint } =
      await props.loadPublicCertificate();
    if (owner !== publicVersion) return;
    if (!certificate?.trim()) throw new Error('public_certificate_unavailable');
    publicCertificate.value = certificate;
    if (
      props.hostManaged &&
      props.requestManagedPrivateKey &&
      typeof fingerprint === 'string' &&
      /^[a-f0-9]{64}$/.test(fingerprint)
    ) {
      managedPrivateKeyFingerprint.value = fingerprint;
    }
  } catch {
    if (owner === publicVersion) publicLoadFailed.value = true;
  } finally {
    if (owner === publicVersion) publicBusy.value = false;
  }
}

async function copyPublicCertificate() {
  if (props.disabled || !publicCertificate.value) return;
  const owner = publicVersion;
  const copied = await copyToClipboard(publicCertificate.value);
  if (owner !== publicVersion) return;
  if (copied) message.success($t('shared.domain.copyCertificateSuccess'));
  else message.error($t('shared.domain.copyCertificateFailed'));
}

async function revealPrivateKey(event: Event) {
  const loadKey = loadPrivateKey.value;
  const form = event.currentTarget as HTMLFormElement;
  const password = new FormData(form).get('password');
  form.reset();
  passwordDraft.value = '';
  if (
    !confirming.value ||
    props.disabled ||
    !loadKey ||
    privateBusy.value ||
    document.hidden ||
    typeof password !== 'string' ||
    !password
  )
    return;

  const owner = ++privateVersion;
  privateBusy.value = true;
  const request = new AbortController();
  privateRequest = request;
  try {
    const result = await loadKey(password, request.signal);
    if (
      owner !== privateVersion ||
      loadKey !== loadPrivateKey.value ||
      document.hidden
    )
      return;
    if (!result.private_key?.trim()) throw new Error('private_key_unavailable');
    confirming.value = false;
    privateKey.value = result.private_key;
    clearTimer = setTimeout(hidePrivateKey, PRIVATE_KEY_VISIBLE_MS);
  } catch {
    if (owner === privateVersion)
      message.error($t('shared.domain.certificateMaterial.privateLoadFailed'));
  } finally {
    if (owner === privateVersion) {
      privateRequest = undefined;
      privateBusy.value = false;
    }
  }
}

async function copyPrivateKey() {
  if (
    props.disabled ||
    document.hidden ||
    !privateKey.value ||
    privateBusy.value
  )
    return;
  const owner = privateVersion;
  privateBusy.value = true;
  const copied = await copyToClipboard(privateKey.value);
  if (owner !== privateVersion) return;
  privateBusy.value = false;
  if (copied) {
    hidePrivateKey();
    message.success($t('shared.domain.certificateMaterial.privateCopySuccess'));
  } else {
    message.error($t('shared.domain.certificateMaterial.privateCopyFailed'));
  }
}

defineExpose({ clear });
</script>

<template>
  <div class="grid min-w-0 grid-cols-1 gap-4 md:grid-cols-2">
    <section class="min-w-0 rounded-lg border border-border p-4">
      <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h4 class="text-sm font-semibold">
          {{ $t('shared.domain.certificateMaterial.privateTitle') }}
        </h4>
        <div v-if="privateKey" class="flex flex-wrap gap-2">
          <Button
            size="small"
            :disabled="disabled"
            :loading="privateBusy"
            @click="copyPrivateKey"
          >
            {{ $t('shared.domain.certificateMaterial.privateCopy') }}
          </Button>
          <Button size="small" @click="hidePrivateKey">
            {{ $t('shared.domain.certificateMaterial.privateHide') }}
          </Button>
        </div>
        <Button
          v-else-if="loadPrivateKey && !confirming"
          size="small"
          :disabled="disabled"
          @click="confirming = true"
        >
          {{ $t('shared.domain.certificateMaterial.privateView') }}
        </Button>
      </div>
      <pre
        v-if="privateKey"
        class="m-0 max-h-56 overflow-auto whitespace-pre-wrap break-all rounded bg-muted p-3 font-mono text-xs"
        :aria-label="$t('shared.domain.certificateMaterial.privateTitle')"
        >{{ privateKey }}</pre
      >
      <form
        v-else-if="confirming"
        ref="passwordForm"
        class="flex flex-col gap-3"
        @submit.prevent="revealPrivateKey"
      >
        <label class="flex flex-col gap-2 text-sm">
          {{ $t('shared.domain.certificateMaterial.password') }}
          <Input.Password
            v-model:value="passwordDraft"
            name="password"
            autocomplete="current-password"
            :maxlength="1024"
            :disabled="privateBusy || disabled"
            required
          />
        </label>
        <div class="flex flex-wrap gap-2">
          <Button
            html-type="submit"
            type="primary"
            size="small"
            :disabled="disabled"
            :loading="privateBusy"
          >
            {{ $t('shared.domain.certificateMaterial.privateConfirm') }}
          </Button>
          <Button size="small" @click="hidePrivateKey">
            {{ $t('common.cancel') }}
          </Button>
        </div>
      </form>
      <p v-else class="text-sm text-muted-foreground">
        {{ $t(privateHint) }}
      </p>
    </section>
    <section class="min-w-0 rounded-lg border border-border p-4">
      <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h4 class="text-sm font-semibold">
          {{ $t('shared.domain.certificateMaterial.publicTitle') }}
        </h4>
        <Button
          v-if="publicCertificate"
          size="small"
          :disabled="disabled"
          @click="copyPublicCertificate"
        >
          {{ $t('shared.domain.copyCertificate') }}
        </Button>
        <Button
          v-else-if="publicLoadFailed"
          size="small"
          :disabled="disabled"
          @click="readPublicCertificate"
        >
          {{ $t('shared.domain.retry') }}
        </Button>
      </div>
      <pre
        v-if="publicCertificate"
        class="m-0 max-h-56 overflow-auto whitespace-pre-wrap break-all rounded bg-muted p-3 font-mono text-xs"
        :aria-label="$t('shared.domain.certificateMaterial.publicTitle')"
        >{{ publicCertificate }}</pre
      >
      <p v-else aria-live="polite" class="text-sm text-muted-foreground">
        {{
          $t(
            publicLoadFailed
              ? 'shared.domain.certificateMaterial.publicLoadFailed'
              : publicCertificateAvailable
                ? 'shared.domain.certificateMaterial.publicLoading'
                : 'shared.domain.certificateMaterial.publicUnavailable',
          )
        }}
      </p>
    </section>
  </div>
</template>
