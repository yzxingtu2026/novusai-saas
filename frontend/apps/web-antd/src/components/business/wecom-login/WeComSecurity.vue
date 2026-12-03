<script setup lang="ts">
import type {
  LoginSide,
  ProviderConfigInfo,
} from '#/api/shared/login-provider';

import { computed, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { Button, Form, Input, message, Select, Switch } from 'ant-design-vue';

import { loginProviderApi } from '#/api/shared/login-provider';
import { $t } from '#/locales';

const props = defineProps<{ side: LoginSide }>();
const route = useRoute();
const router = useRouter();
const visible = ref(false);
const busy = ref(false);
const bound = ref(false);
const member = ref('');
const password = ref('');
const configInfo = ref<null | ProviderConfigInfo>(null);
const form = ref({
  agent_id: '',
  callback_host: '',
  corp_id: '',
  enabled: false,
  secret: '',
});
const callbackUrl = computed(() =>
  form.value.callback_host
    ? `https://${form.value.callback_host}/api/public/login-provider/${props.side}/callback`
    : '',
);

async function refresh() {
  try {
    const binding = await loginProviderApi.binding(props.side);
    visible.value = true;
    bound.value = binding.bound;
    member.value = binding.userid ?? '';
  } catch {
    visible.value = false;
    return;
  }
  try {
    const info = await loginProviderApi.config(props.side);
    configInfo.value = info;
    form.value = {
      agent_id: info.config?.agent_id ?? '',
      callback_host: info.config?.callback_host ?? info.domains[0] ?? '',
      corp_id: info.config?.corp_id ?? '',
      enabled: info.config?.enabled ?? false,
      secret: '',
    };
  } catch {
    configInfo.value = null;
  }
}

onMounted(async () => {
  const ticket = route.query.wecom_ticket;
  if (typeof ticket === 'string') {
    const query = { ...route.query };
    delete query.wecom_ticket;
    if (import.meta.env.VITE_ROUTER_HISTORY !== 'hash') {
      window.history.replaceState(window.history.state, '', route.path);
    }
    await router.replace({ path: route.path, query });
    try {
      await loginProviderApi.exchangeBinding(props.side, ticket);
      message.success($t('shared.wecomLogin.bindSuccess'));
    } catch (error) {
      message.error(
        error instanceof Error ? error.message : $t('shared.wecomLogin.failed'),
      );
    }
  }
  await refresh();
});

async function save() {
  try {
    busy.value = true;
    await loginProviderApi.saveConfig(props.side, { ...form.value });
    form.value.secret = '';
    message.success($t('shared.wecomLogin.saved'));
    await refresh();
  } catch (error) {
    message.error(
      error instanceof Error ? error.message : $t('shared.wecomLogin.failed'),
    );
  } finally {
    busy.value = false;
  }
}

async function test() {
  try {
    busy.value = true;
    const result = await loginProviderApi.test(props.side);
    if (result.credentials_valid) {
      message.success($t('shared.wecomLogin.credentialOk'));
    } else {
      message.error($t('shared.wecomLogin.credentialFail'));
    }
  } catch (error) {
    message.error(
      error instanceof Error ? error.message : $t('shared.wecomLogin.failed'),
    );
  } finally {
    busy.value = false;
  }
}

async function bind() {
  try {
    busy.value = true;
    const result = await loginProviderApi.startBinding(
      props.side,
      password.value,
    );
    password.value = '';
    window.location.assign(result.authorize_url);
  } catch (error) {
    message.error(
      error instanceof Error ? error.message : $t('shared.wecomLogin.failed'),
    );
    busy.value = false;
  }
}

async function unbind() {
  try {
    busy.value = true;
    await loginProviderApi.unbind(props.side, password.value);
    password.value = '';
    message.success($t('shared.wecomLogin.removeSuccess'));
    await refresh();
  } catch (error) {
    message.error(
      error instanceof Error ? error.message : $t('shared.wecomLogin.failed'),
    );
  } finally {
    busy.value = false;
  }
}

async function copyCallback() {
  try {
    await navigator.clipboard.writeText(callbackUrl.value);
    message.success($t('shared.wecomLogin.copy'));
  } catch {
    message.error($t('shared.wecomLogin.failed'));
  }
}
</script>

<template>
  <section v-if="visible" class="mt-8 max-w-xl border-t pt-6">
    <h3 class="mb-3 text-base font-semibold">
      {{ $t('shared.wecomLogin.security') }}
    </h3>
    <p class="mb-3">
      {{
        bound ? $t('shared.wecomLogin.bound') : $t('shared.wecomLogin.unbound')
      }}
      <span v-if="member" class="ml-2">{{ member }}</span>
    </p>
    <Input.Password
      v-model:value="password"
      class="mb-3"
      :placeholder="$t('shared.wecomLogin.password')"
    />
    <div class="flex flex-wrap gap-2">
      <Button :loading="busy" @click="bind">
        {{ $t('shared.wecomLogin.bind') }}
      </Button>
      <Button v-if="bound" :loading="busy" danger @click="unbind">
        {{ $t('shared.wecomLogin.remove') }}
      </Button>
    </div>

    <div v-if="configInfo" class="mt-8 border-t pt-6">
      <h3 class="mb-3 text-base font-semibold">
        {{ $t('shared.wecomLogin.configured') }}
      </h3>
      <Form layout="vertical">
        <Form.Item :label="$t('shared.wecomLogin.corpId')">
          <Input v-model:value="form.corp_id" />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.agentId')">
          <Input v-model:value="form.agent_id" />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.secret')">
          <Input.Password
            v-model:value="form.secret"
            autocomplete="new-password"
          />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.domain')">
          <Select
            v-model:value="form.callback_host"
            :options="
              configInfo.domains.map((domain) => ({
                label: domain,
                value: domain,
              }))
            "
          />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.enabled')">
          <Switch v-model:checked="form.enabled" />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.callback')">
          <div class="flex flex-wrap items-center gap-2 break-all">
            <span>{{ callbackUrl }}</span>
            <Button size="small" @click="copyCallback">
              {{ $t('shared.wecomLogin.copy') }}
            </Button>
          </div>
        </Form.Item>
        <div class="flex flex-wrap gap-2">
          <Button type="primary" :loading="busy" @click="save">
            {{ $t('shared.wecomLogin.save') }}
          </Button>
          <Button :loading="busy" @click="test">
            {{ $t('shared.wecomLogin.test') }}
          </Button>
        </div>
      </Form>
    </div>
  </section>
</template>
