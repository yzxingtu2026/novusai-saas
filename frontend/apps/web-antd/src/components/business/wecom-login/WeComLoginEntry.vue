<script setup lang="ts">
import type { LoginSide } from '#/api/shared/login-provider';

import { onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { Button, message } from 'ant-design-vue';

import { loginProviderApi } from '#/api/shared/login-provider';
import { $t } from '#/locales';
import { useMultiAuthStore } from '#/store';

const props = defineProps<{ side: LoginSide }>();
const route = useRoute();
const router = useRouter();
const auth = useMultiAuthStore();
const available = ref(false);
const busy = ref(false);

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
      busy.value = true;
      const tokens = await loginProviderApi.exchangeLogin(props.side, ticket);
      await auth.completeProviderLogin(props.side, {
        accessToken: tokens.access_token,
        refreshToken: tokens.refresh_token,
      });
    } catch (error) {
      message.error(
        error instanceof Error ? error.message : $t('shared.wecomLogin.failed'),
      );
    } finally {
      busy.value = false;
    }
  }
  try {
    const status = await loginProviderApi.availability(props.side);
    available.value = status.available;
  } catch {
    available.value = false;
  }
});

async function start() {
  try {
    busy.value = true;
    const result = await loginProviderApi.startLogin(props.side);
    window.location.assign(result.authorize_url);
  } catch (error) {
    message.error(
      error instanceof Error ? error.message : $t('shared.wecomLogin.failed'),
    );
    busy.value = false;
  }
}
</script>

<template>
  <div v-if="available" class="mt-4 flex justify-center px-3">
    <Button class="w-full max-w-sm" :loading="busy" @click="start">
      {{ $t('shared.wecomLogin.scan') }}
    </Button>
  </div>
</template>
