<script setup lang="ts">
import type { LoginSide } from '#/api/shared/login-provider';

import { onMounted, onUnmounted, ref } from 'vue';
import { useRoute } from 'vue-router';

import { Alert, Button, Form, Input, message, Modal } from 'ant-design-vue';

import {
  loginProviderApi,
  LoginProviderRequestError,
} from '#/api/shared/login-provider';
import { $t } from '#/locales';
import { resolveWeComAuthorization } from '#/utils/login-provider-navigation';

const props = defineProps<{ side: LoginSide }>();
const route = useRoute();
const available = ref(false);
const busy = ref(false);
const confirming = ref(false);
const bound = ref(false);
const checking = ref(false);
const guidance = ref<
  'bindingUnavailable' | 'loadSecurityFailed' | 'signInRequired'
>();
const formContainer = ref<HTMLElement>();
const password = ref('');
let confirmation: ReturnType<typeof Modal.confirm> | undefined;
let active = true;

function loginErrorStatus(error: unknown) {
  return error instanceof LoginProviderRequestError ? error.status : undefined;
}

async function loadBinding() {
  if (checking.value) return;
  checking.value = true;
  const [binding, availability] = await Promise.allSettled([
    loginProviderApi.binding(props.side),
    loginProviderApi.availability(props.side),
  ]);
  if (!active) return;
  checking.value = false;
  const isAvailable =
    availability.status === 'fulfilled' && availability.value.available;
  if (binding.status === 'rejected') {
    if (!isAvailable && route.query.tab !== 'password') return;
    const status = loginErrorStatus(binding.reason);
    if (status === 401) guidance.value = 'signInRequired';
    else if (status === 403 || status === 404)
      guidance.value = 'bindingUnavailable';
    else guidance.value = 'loadSecurityFailed';
    return;
  }
  bound.value = binding.value.bound;
  available.value = isAvailable;
  if (isAvailable || bound.value) {
    guidance.value = undefined;
  } else {
    guidance.value =
      availability.status === 'rejected'
        ? 'loadSecurityFailed'
        : 'bindingUnavailable';
  }
}

onMounted(loadBinding);

onUnmounted(() => {
  active = false;
  confirmation?.destroy();
  clearPassword();
});

function passwordInput(): HTMLInputElement | null {
  return formContainer.value?.querySelector('input[type="password"]') ?? null;
}

function clearPassword() {
  const input = passwordInput();
  if (input) input.value = '';
  password.value = '';
}

function takePassword(): null | string {
  const input = passwordInput();
  if (!input?.value) {
    message.error($t('shared.wecomLogin.passwordRequired'));
    input?.focus();
    return null;
  }
  const value = input.value;
  clearPassword();
  return value;
}

function onSubmit() {
  if (busy.value || !available.value || bound.value) return;
  const currentPassword = takePassword();
  if (currentPassword !== null) void bind(currentPassword);
}

async function bind(currentPassword: string) {
  if (!available.value || bound.value || busy.value) return;
  busy.value = true;
  try {
    const result = await loginProviderApi.startBinding(
      props.side,
      currentPassword,
    );
    if (!active) return;
    const target = resolveWeComAuthorization(result.authorize_url);
    if (!target) {
      message.error($t('shared.wecomLogin.bindFailed'));
      return;
    }
    window.location.assign(target);
  } catch (error) {
    if (active)
      message.error(
        $t(
          loginErrorStatus(error) === 401
            ? 'shared.wecomLogin.signInRequired'
            : 'shared.wecomLogin.bindFailed',
        ),
      );
  } finally {
    busy.value = false;
  }
}

function confirmUnbind() {
  if (!bound.value || busy.value || confirming.value) return;
  const currentPassword = takePassword();
  if (currentPassword === null) return;
  confirming.value = true;
  confirmation = Modal.confirm({
    title: $t('shared.wecomLogin.removeConfirm'),
    onCancel: () => {
      confirming.value = false;
      confirmation = undefined;
    },
    onOk: async () => {
      try {
        await unbind(currentPassword);
      } finally {
        confirming.value = false;
        confirmation = undefined;
      }
    },
  });
}

async function unbind(currentPassword: string) {
  if (!bound.value || busy.value) return;
  busy.value = true;
  try {
    const result = await loginProviderApi.unbind(props.side, currentPassword);
    if (!active) return;
    if (result.bound) {
      message.error($t('shared.wecomLogin.removeFailed'));
      return;
    }
    bound.value = false;
    if (!available.value) guidance.value = 'bindingUnavailable';
    message.success($t('shared.wecomLogin.removeSuccess'));
  } catch (error) {
    if (active)
      message.error(
        $t(
          loginErrorStatus(error) === 401
            ? 'shared.wecomLogin.signInRequired'
            : 'shared.wecomLogin.removeFailed',
        ),
      );
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section
    v-if="available || bound || guidance"
    class="mt-8 max-w-xl border-t pt-6"
  >
    <h3 class="mb-3 text-base font-semibold">
      {{ $t('shared.wecomLogin.security') }}
    </h3>
    <Alert
      v-if="guidance"
      show-icon
      :type="guidance === 'loadSecurityFailed' ? 'error' : 'info'"
      :message="$t(`shared.wecomLogin.${guidance}`)"
    >
      <template v-if="guidance === 'loadSecurityFailed'" #action>
        <Button size="small" :loading="checking" @click="loadBinding">
          {{ $t('shared.wecomLogin.retrySecurity') }}
        </Button>
      </template>
    </Alert>
    <p v-if="available || bound" class="mb-3">
      {{
        bound ? $t('shared.wecomLogin.bound') : $t('shared.wecomLogin.unbound')
      }}
    </p>
    <div v-if="available || bound" ref="formContainer">
      <Form layout="vertical" @submit.capture.prevent="onSubmit">
        <Form.Item
          :label="$t('shared.wecomLogin.password')"
          html-for="wecom-current-password"
          name="current_password"
        >
          <Input.Password
            id="wecom-current-password"
            v-model:value="password"
            autocomplete="current-password"
            :disabled="busy"
          />
        </Form.Item>
        <template v-if="bound">
          <Button
            :loading="busy"
            :disabled="confirming"
            danger
            html-type="button"
            @click="confirmUnbind"
          >
            {{ $t('shared.wecomLogin.remove') }}
          </Button>
        </template>
        <Button v-else :loading="busy" html-type="submit">
          {{ $t('shared.wecomLogin.bind') }}
        </Button>
      </Form>
    </div>
  </section>
</template>
