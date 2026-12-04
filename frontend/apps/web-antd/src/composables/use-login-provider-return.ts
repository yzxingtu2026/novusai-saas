import type { Router } from 'vue-router';

import type { LoginProviderReturn } from '#/utils/login-provider-navigation';

import { message } from 'ant-design-vue';

import { loginProviderApi } from '#/api/shared/login-provider';
import { LOGIN_PATHS } from '#/constants/endpoints';
import { $t } from '#/locales';
import { useMultiAuthStore, usePublicConfigStore } from '#/store';
import { consumeWeComLoginTarget } from '#/utils/login-provider-navigation';

export async function finishLoginProviderReturn(
  router: Router,
  returned: LoginProviderReturn,
) {
  const { flow, result, side } = returned;
  const auth = useMultiAuthStore();
  const publicConfig = usePublicConfigStore();

  try {
    await router.isReady();
    if (
      !publicConfig.isDomainDetected ||
      publicConfig.isDomainTenantDomain !== (side === 'tenant')
    ) {
      return;
    }

    if (flow === 'bind') {
      if (!auth.isAuthenticated(side)) {
        await router.replace(LOGIN_PATHS[side]);
        message.error($t('shared.wecomLogin.bindingSessionRequired'));
        return;
      }
      await finishBinding(router, returned);
      return;
    }

    if (auth.isAuthenticated(side)) return;
    const target = consumeWeComLoginTarget(side);
    await router.replace({
      path: LOGIN_PATHS[side],
      query: target ? { redirect: target } : undefined,
    });
    if (result === 'error') {
      message.error($t('shared.wecomLogin.authorizationIncomplete'));
      return;
    }
    if (router.currentRoute.value.path !== LOGIN_PATHS[side]) return;
    const tokens = await loginProviderApi.exchangeLogin(side);
    if (
      !(await auth.completeProviderLogin(side, {
        accessToken: tokens.access_token,
        refreshToken: tokens.refresh_token,
      }))
    ) {
      message.error($t('shared.wecomLogin.failed'));
    }
  } catch {
    message.error($t('shared.wecomLogin.failed'));
  }
}

async function finishBinding(router: Router, returned: LoginProviderReturn) {
  let bound = false;
  if (returned.result === 'ok') {
    try {
      const result = await loginProviderApi.exchangeBinding(returned.side);
      bound = result.bound;
    } catch {
      // The localized result is shown once on the profile screen.
      // 返回个人中心后统一显示一次结果。
    }
  }
  await router.replace({
    path: `/${returned.side}/profile`,
    query: { tab: 'password' },
  });
  if (bound) {
    message.success($t('shared.wecomLogin.bindSuccess'));
  } else {
    message.error($t('shared.wecomLogin.authorizationIncomplete'));
  }
}
