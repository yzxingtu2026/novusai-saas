<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useRoute } from 'vue-router';

import { Button, Card, Form, Input, message, Select, Switch } from 'ant-design-vue';
import { $t, getAuthToken } from '@novus/plugin-shared';

const side = useRoute().path.startsWith('/admin/') ? 'admin' : 'tenant';
const base = `/${side}/login-provider`;
const domains = ref<string[]>([]);
const loading = ref(true);
const saving = ref(false);
const error = ref('');
const configured = ref(false);
const form = ref({ corp_id: '', agent_id: '', secret: '', callback_host: '', enabled: false });
const callback = computed(() => form.value.callback_host
  ? `https://${form.value.callback_host}/api/public/login-provider/${side}/callback`
  : '');

async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const token = getAuthToken();
  const response = await fetch(`${base}${path}`, {
    method,
    credentials: 'same-origin',
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(body ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json();
  if (!response.ok || data.code !== 0) throw new Error(data.message || 'Request failed');
  return data.data as T;
}

async function load() {
  try {
    const data = await api<{ config: null | { corp_id: string; agent_id: string; callback_host: string; enabled: boolean }; domains: string[] }>('/config');
    domains.value = data.domains;
    configured.value = Boolean(data.config);
    form.value = {
      corp_id: data.config?.corp_id ?? '',
      agent_id: data.config?.agent_id ?? '',
      secret: '',
      callback_host: data.config?.callback_host ?? data.domains[0] ?? '',
      enabled: data.config?.enabled ?? false,
    };
    error.value = '';
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : 'Request failed';
  } finally {
    loading.value = false;
  }
}

onMounted(load);

async function save() {
  try {
    saving.value = true;
    await api('/config', 'PUT', form.value);
    form.value.secret = '';
    message.success($t('shared.wecomLogin.saved'));
    await load();
  } catch (cause) {
    message.error(cause instanceof Error ? cause.message : $t('shared.wecomLogin.failed'));
  } finally {
    saving.value = false;
  }
}

async function test() {
  try {
    saving.value = true;
    const result = await api<{ credentials_valid: boolean }>('/test', 'POST');
    if (result.credentials_valid) message.success($t('shared.wecomLogin.credentialOk'));
    else message.error($t('shared.wecomLogin.credentialFail'));
  } catch (cause) {
    message.error(cause instanceof Error ? cause.message : $t('shared.wecomLogin.failed'));
  } finally {
    saving.value = false;
  }
}

async function copy() {
  try {
    await navigator.clipboard.writeText(callback.value);
    message.success($t('shared.wecomLogin.copy'));
  } catch {
    message.error($t('shared.wecomLogin.failed'));
  }
}
</script>

<template>
  <div class="p-4 md:p-6">
    <Card :title="$t('shared.wecomLogin.configured')" :loading="loading" class="max-w-2xl">
      <p v-if="error">{{ error }}</p>
      <Form v-else layout="vertical">
        <Form.Item :label="$t('shared.wecomLogin.corpId')">
          <Input v-model:value="form.corp_id" />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.agentId')">
          <Input v-model:value="form.agent_id" />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.secret')">
          <Input.Password v-model:value="form.secret" autocomplete="new-password" />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.domain')">
          <Select v-model:value="form.callback_host" :options="domains.map((domain) => ({ label: domain, value: domain }))" />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.enabled')">
          <Switch v-model:checked="form.enabled" />
        </Form.Item>
        <Form.Item :label="$t('shared.wecomLogin.callback')">
          <div class="flex flex-wrap items-center gap-2 break-all">
            <span>{{ callback }}</span>
            <Button size="small" @click="copy">{{ $t('shared.wecomLogin.copy') }}</Button>
          </div>
        </Form.Item>
        <div class="flex flex-wrap gap-2">
          <Button type="primary" :loading="saving" @click="save">{{ $t('shared.wecomLogin.save') }}</Button>
          <Button v-if="configured" :loading="saving" @click="test">{{ $t('shared.wecomLogin.test') }}</Button>
        </div>
      </Form>
    </Card>
  </div>
</template>
