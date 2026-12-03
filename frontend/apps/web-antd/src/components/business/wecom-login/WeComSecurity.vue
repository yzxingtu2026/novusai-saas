<script setup lang="ts">
import type { LoginSide } from '#/api/shared/login-provider';

import { onMounted, onUnmounted, ref } from 'vue';

import { Button, Form, Input, message, Popconfirm } from 'ant-design-vue';

import { loginProviderApi } from '#/api/shared/login-provider';
import { $t } from '#/locales';
import { resolveWeComAuthorization } from '#/utils/login-provider-navigation';

const props = defineProps<{ side: LoginSide }>();
const available = ref(false);
const busy = ref(false);
const bound = ref(false);
const password = ref('');
let active = true;

onMounted(async () => {
  const [binding, status] = await Promise.allSettled([
    loginProviderApi.binding(props.side),
    loginProviderApi.availability(props.side),
  ]);
  if (!active || binding.status !== 'fulfilled') return;
  bound.value = binding.value.bound;
  available.value = status.status === 'fulfilled' && status.value.available;
});

onUnmounted(() => {
  active = false;
  password.value = '';
});

async function bind() {
  if (!available.value || bound.value || busy.value || !password.value) return;
  const currentPassword = password.value;
  password.value = '';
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
  } catch {
    if (active) message.error($t('shared.wecomLogin.bindFailed'));
  } finally {
    busy.value = false;
  }
}

async function unbind() {
  if (!bound.value || busy.value || !password.value) return;
  const currentPassword = password.value;
  password.value = '';
  busy.value = true;
  try {
    const result = await loginProviderApi.unbind(props.side, currentPassword);
    if (!active) return;
    if (result.bound) {
      message.error($t('shared.wecomLogin.removeFailed'));
      return;
    }
    bound.value = false;
    message.success($t('shared.wecomLogin.removeSuccess'));
  } catch {
    if (active) message.error($t('shared.wecomLogin.removeFailed'));
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section v-if="available || bound" class="mt-8 max-w-xl border-t pt-6">
    <h3 class="mb-3 text-base font-semibold">
      {{ $t('shared.wecomLogin.security') }}
    </h3>
    <p class="mb-3">
      {{
        bound ? $t('shared.wecomLogin.bound') : $t('shared.wecomLogin.unbound')
      }}
    </p>
    <Form layout="vertical" @finish="bind">
      <Form.Item name="current_password">
        <template #label>
          <label for="wecom-current-password">
            {{ $t('shared.wecomLogin.password') }}
          </label>
        </template>
        <Input.Password
          id="wecom-current-password"
          v-model:value="password"
          autocomplete="current-password"
          :disabled="busy"
        />
      </Form.Item>
      <Popconfirm
        v-if="bound"
        :title="$t('shared.wecomLogin.removeConfirm')"
        @confirm="unbind"
      >
        <Button :disabled="!password" :loading="busy" danger html-type="button">
          {{ $t('shared.wecomLogin.remove') }}
        </Button>
      </Popconfirm>
      <Button v-else :disabled="!password" :loading="busy" html-type="submit">
        {{ $t('shared.wecomLogin.bind') }}
      </Button>
    </Form>
  </section>
</template>
