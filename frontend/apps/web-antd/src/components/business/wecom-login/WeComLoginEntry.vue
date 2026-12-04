<script setup lang="ts">
import type { LoginSide } from '#/api/shared/login-provider';

import { onMounted, ref } from 'vue';
import { useRoute } from 'vue-router';

import { Button, message } from 'ant-design-vue';

import { loginProviderApi } from '#/api/shared/login-provider';
import { $t } from '#/locales';
import {
  resolveWeComAuthorization,
  saveWeComLoginTarget,
} from '#/utils/login-provider-navigation';

const props = defineProps<{ disabled?: boolean; side: LoginSide }>();
const available = ref(false);
const busy = ref(false);
const route = useRoute();

onMounted(async () => {
  try {
    const status = await loginProviderApi.availability(props.side);
    available.value = status.available;
  } catch {
    available.value = false;
  }
});

async function start() {
  if (!available.value || busy.value || props.disabled) return;
  busy.value = true;
  saveWeComLoginTarget(props.side, route.query.redirect);
  try {
    const result = await loginProviderApi.startLogin(props.side);
    const target = resolveWeComAuthorization(result.authorize_url);
    if (!target) {
      message.error($t('shared.wecomLogin.failed'));
      return;
    }
    window.location.assign(target);
  } catch {
    message.error($t('shared.wecomLogin.failed'));
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <Button
    v-if="available"
    block
    class="mt-3"
    :disabled="disabled"
    html-type="button"
    :loading="busy"
    size="large"
    @click="start"
  >
    {{ $t('shared.wecomLogin.scan') }}
  </Button>
</template>
