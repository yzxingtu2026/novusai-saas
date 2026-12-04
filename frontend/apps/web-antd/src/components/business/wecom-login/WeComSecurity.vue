<script setup lang="ts">
import type { LoginSide } from '#/api/shared/login-provider';

import { onMounted, onUnmounted, ref, useTemplateRef } from 'vue';
import { useRoute } from 'vue-router';

import {
  Alert,
  Button,
  Form,
  Input,
  message,
  Popconfirm,
} from 'ant-design-vue';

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
const bound = ref(false);
const checking = ref(false);
const guidance = ref<
  'bindingUnavailable' | 'loadSecurityFailed' | 'signInRequired'
>();
const password = ref('');
const passwordMissing = ref(false);
const securitySection = useTemplateRef<HTMLElement>('securitySection');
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
  password.value = '';
});

function takeCurrentPassword() {
  const input = securitySection.value?.querySelector<HTMLInputElement>(
    'input[name="current_password"]',
  );
  if (!input?.value) {
    passwordMissing.value = true;
    input?.focus();
    return;
  }

  const currentPassword = input.value;
  // Password managers may fill the native input without updating Vue state.
  input.value = '';
  password.value = '';
  passwordMissing.value = false;
  return currentPassword;
}

async function bind() {
  if (!available.value || bound.value || busy.value) return;
  const currentPassword = takeCurrentPassword();
  if (!currentPassword) return;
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

async function unbind() {
  if (!bound.value || busy.value) return;
  const currentPassword = takeCurrentPassword();
  if (!currentPassword) return;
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
    ref="securitySection"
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
    <Form v-if="available || bound" layout="vertical" @submit="bind">
      <Form.Item
        :label="$t('shared.wecomLogin.password')"
        html-for="wecom-current-password"
        :help="
          passwordMissing ? $t('shared.wecomLogin.passwordRequired') : undefined
        "
        :validate-status="passwordMissing ? 'error' : undefined"
      >
        <Input.Password
          id="wecom-current-password"
          v-model:value="password"
          name="current_password"
          autocomplete="current-password"
          :disabled="busy"
          :aria-invalid="passwordMissing"
          @input="passwordMissing = false"
        />
      </Form.Item>
      <Popconfirm
        v-if="bound"
        :title="$t('shared.wecomLogin.removeConfirm')"
        @confirm="unbind"
      >
        <Button :loading="busy" danger html-type="button">
          {{ $t('shared.wecomLogin.remove') }}
        </Button>
      </Popconfirm>
      <Button v-else :loading="busy" type="primary" html-type="submit">
        {{ $t('shared.wecomLogin.bind') }}
      </Button>
    </Form>
  </section>
</template>
