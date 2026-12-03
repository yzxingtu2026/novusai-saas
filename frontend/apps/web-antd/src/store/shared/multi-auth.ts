/**
 * Multi-endpoint authentication store / 多端认证 Store
 * Supports admin, tenant, and user authentication modes.
 * 支持平台管理端、企业后台、企业用户端三种认证模式。
 *
 * Token storage strategy / Token 存储策略：
 * - Uses TokenStorage for endpoint-separated storage; tokens don't interfere across endpoints.
 * - Logout only clears the current endpoint's token, not others.
 */
import type { UserInfo } from '@vben/types';

import type {
  AIAvailabilityInfo,
  BaseUserInfo,
  LoginByCodeParams,
  LoginParams,
} from '#/api/shared/types';
import type { ApiEndpoint } from '#/types/endpoint';

import { computed, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { useAccessStore, useTabbarStore, useUserStore } from '@vben/stores';

import { notification } from 'ant-design-vue';
import { defineStore } from 'pinia';

import {
  adminChangePasswordApi,
  adminLoginApi,
  adminLogoutApi,
  getAdminInfoApi,
} from '#/api/admin/auth';
import {
  getTenantAdminInfoApi,
  tenantChangePasswordApi,
  tenantLoginApi,
  tenantLogoutApi,
} from '#/api/tenant/auth';
import {
  getUserInfoApi,
  userChangePasswordApi,
  userLoginApi,
  userLoginByCodeApi,
  userLogoutApi,
  userSendLoginCodeApi,
} from '#/api/user/auth';
import {
  HOME_PATHS,
  LOGIN_PATHS,
  normalizeEndpointNavigationPath,
  resolveHomePathByPath,
  resolveLoginPathByPath,
} from '#/constants/endpoints';
import { $t } from '#/locales';
import { getEndpointFromPath } from '#/utils';
import { toAvatarDisplayUrl } from '#/utils/image';
import { refreshEndpointToken } from '#/utils/request/instance';
import { clearPersistedTabbarStorage } from '#/utils/tabbar-storage';

import { TokenStorage } from './token-storage';
import { useUserPreferenceStore } from './user-preference';

type MultiAuthUserInfo = AIAvailabilityInfo & UserInfo;

export const useMultiAuthStore = defineStore('multi-auth', () => {
  const accessStore = useAccessStore();
  const userStore = useUserStore();
  const router = useRouter();
  const route = useRoute();

  const loginLoading = ref(false);

  /** Current API endpoint type / 当前 API 端类型 */
  const currentEndpoint = computed<ApiEndpoint>(() => {
    return getEndpointFromPath(route.path) as ApiEndpoint;
  });

  /** Current endpoint login path / 当前端的登录路径 */
  const currentLoginPath = computed(() => {
    return resolveLoginPathByPath(route.path);
  });

  /** Current endpoint default home path / 当前端的默认首页路径 */
  const currentHomePath = computed(() => {
    return resolveHomePathByPath(route.path);
  });

  function resolvePostLoginTarget(endpoint: ApiEndpoint): string {
    const rawRedirect = route.query.redirect;
    const redirect =
      typeof rawRedirect === 'string'
        ? normalizeEndpointNavigationPath(rawRedirect, endpoint)
        : '';
    const fallbackHome = normalizeEndpointNavigationPath(
      HOME_PATHS[endpoint],
      endpoint,
    );

    return redirect || fallbackHome;
  }

  function getAIAvailabilityInfo(
    userInfo: BaseUserInfo | null | undefined,
  ): AIAvailabilityInfo {
    return {
      accountAIEnabled: userInfo?.accountAIEnabled,
      aiChatEnabled: userInfo?.aiChatEnabled,
      aiUnavailableReason: userInfo?.aiUnavailableReason,
      tenantPlanAIEnabled: userInfo?.tenantPlanAIEnabled,
    };
  }

  function buildVbenUserInfo(
    userInfo: BaseUserInfo | null | undefined,
    endpoint: ApiEndpoint,
    token: string,
  ): MultiAuthUserInfo {
    return {
      avatar: toAvatarDisplayUrl(userInfo?.avatar),
      desc: '',
      homePath: normalizeEndpointNavigationPath(userInfo?.homePath, endpoint),
      realName: userInfo?.realName || '',
      roles: userInfo?.roles || [],
      token,
      userId: String(userInfo?.id || ''),
      username: userInfo?.username || '',
      ...getAIAvailabilityInfo(userInfo),
    };
  }

  /**
   * Get auth API for the current endpoint / 获取当前端对应的 API
   */
  function getAuthApi(endpoint?: ApiEndpoint) {
    const ep = endpoint || currentEndpoint.value;
    switch (ep) {
      case 'admin': {
        return {
          changePassword: adminChangePasswordApi,
          getUserInfo: getAdminInfoApi,
          login: adminLoginApi,
          logout: adminLogoutApi,
        };
      }
      case 'tenant': {
        return {
          changePassword: tenantChangePasswordApi,
          getUserInfo: getTenantAdminInfoApi,
          login: tenantLoginApi,
          logout: tenantLogoutApi,
        };
      }
      default: {
        return {
          changePassword: userChangePasswordApi,
          getUserInfo: getUserInfoApi,
          login: userLoginApi,
          loginByCode: userLoginByCodeApi,
          logout: userLogoutApi,
          sendLoginCode: userSendLoginCodeApi,
        };
      }
    }
  }

  async function finalizeLoginSuccess(
    endpoint: ApiEndpoint,
    tokens: { accessToken: string; refreshToken?: string },
    onSuccess?: () => Promise<void> | void,
  ): Promise<BaseUserInfo | null> {
    const { accessToken, refreshToken } = tokens;
    const homePath = normalizeEndpointNavigationPath(
      HOME_PATHS[endpoint],
      endpoint,
    );
    const postLoginTarget = resolvePostLoginTarget(endpoint);

    if (!accessToken) {
      return null;
    }

    TokenStorage.setToken(endpoint, accessToken);
    if (refreshToken) {
      TokenStorage.setRefreshToken(endpoint, refreshToken);
    }

    accessStore.setAccessToken(accessToken);
    if (refreshToken) {
      accessStore.setRefreshToken(refreshToken);
    }

    const userInfo = await fetchUserInfo(endpoint);

    const preferenceStore = useUserPreferenceStore();
    if (endpoint === 'admin' || endpoint === 'tenant') {
      preferenceStore.loadPreferences(endpoint).catch(() => {});
    }

    const vbenUserInfo = buildVbenUserInfo(userInfo, endpoint, accessToken);

    userStore.setUserInfo(vbenUserInfo);

    if (accessStore.loginExpired) {
      accessStore.setLoginExpired(false);
    } else if (onSuccess) {
      await onSuccess();
    } else {
      await router.push(postLoginTarget || vbenUserInfo.homePath || homePath);
    }

    if (vbenUserInfo.realName) {
      notification.success({
        description: `${$t('authentication.loginSuccessDesc')}:${vbenUserInfo.realName}`,
        duration: 3,
        message: $t('authentication.loginSuccess'),
      });
    }

    return userInfo;
  }

  /**
   * Login / 登录
   * @param params Login parameters (username, password, optional captcha fields) / 登录参数
   * @param endpoint Endpoint type (optional, defaults to current route) / 指定端类型
   * @param onSuccess Login success callback / 登录成功回调
   * @returns { userInfo, captchaRequired } - null userInfo = login failed / captchaRequired = needs captcha
   */
  async function authLogin(
    params: LoginParams | Record<string, unknown>,
    endpoint?: ApiEndpoint,
    onSuccess?: () => Promise<void> | void,
  ) {
    const ep = endpoint || currentEndpoint.value;
    const api = getAuthApi(ep);

    let userInfo: BaseUserInfo | null = null;
    let captchaRequired = false;

    try {
      loginLoading.value = true;

      const normalizeOptional = (value: unknown): string | undefined => {
        if (value === null || value === undefined) {
          return undefined;
        }
        const normalized = String(value).trim();
        return normalized || undefined;
      };
      const username = normalizeOptional(params.username) ?? '';
      const password = normalizeOptional(params.password) ?? '';

      // Pass full login params (including captcha params) / 传递完整的登录参数
      const { accessToken, refreshToken } = await api.login({
        captchaChallengeId: normalizeOptional(params.captchaChallengeId),
        captchaProviderCode: normalizeOptional(params.captchaProviderCode),
        captchaSolution: normalizeOptional(params.captchaSolution),
        captchaType: normalizeOptional(params.captchaType),
        password,
        tenantCode: normalizeOptional(params.tenantCode),
        username,
      });

      userInfo = await finalizeLoginSuccess(
        ep,
        { accessToken, refreshToken },
        onSuccess,
      );
    } catch (error: unknown) {
      // Check if error response contains captcha_required field / 检查错误响应中是否包含 captcha_required
      const err = error as {
        response?: {
          data?: {
            data?: {
              captcha_required?: boolean;
            };
          };
        };
      };
      const responseData = err?.response?.data;
      if (responseData?.data?.captcha_required) {
        captchaRequired = true;
      }
      // Error handled by axios interceptor; catch to prevent bubbling / 错误已由拦截器处理
    } finally {
      loginLoading.value = false;
    }

    return { captchaRequired, userInfo };
  }

  async function authCodeLogin(
    params: LoginByCodeParams | Record<string, unknown>,
    endpoint?: ApiEndpoint,
    onSuccess?: () => Promise<void> | void,
  ) {
    const ep = endpoint || currentEndpoint.value;
    const api = getAuthApi(ep);

    let userInfo: BaseUserInfo | null = null;
    let captchaRequired = false;

    try {
      loginLoading.value = true;

      const normalizeOptional = (value: unknown): string | undefined => {
        if (value === null || value === undefined) {
          return undefined;
        }
        const normalized = String(value).trim();
        return normalized || undefined;
      };

      if (!('loginByCode' in api) || typeof api.loginByCode !== 'function') {
        throw new Error(`Code login is not supported for endpoint: ${ep}`);
      }

      const { accessToken, refreshToken } = await api.loginByCode({
        channel: (params.channel as 'email' | 'sms') ?? 'email',
        code: normalizeOptional(params.code) ?? '',
        email: normalizeOptional(params.email),
        phone: normalizeOptional(params.phone),
        tenantCode: normalizeOptional(params.tenantCode),
      });

      userInfo = await finalizeLoginSuccess(
        ep,
        { accessToken, refreshToken },
        onSuccess,
      );
    } catch (error: unknown) {
      const err = error as {
        response?: {
          data?: {
            data?: {
              captcha_required?: boolean;
            };
          };
        };
      };
      const responseData = err?.response?.data;
      if (responseData?.data?.captcha_required) {
        captchaRequired = true;
      }
    } finally {
      loginLoading.value = false;
    }

    return { captchaRequired, userInfo };
  }

  /** Complete an already verified plugin login through the normal session path. */
  async function completeProviderLogin(
    endpoint: 'admin' | 'tenant',
    tokens: { accessToken: string; refreshToken: string },
  ) {
    if (
      loginLoading.value ||
      !tokens.accessToken ||
      !tokens.refreshToken ||
      TokenStorage.hasToken(endpoint)
    ) {
      return null;
    }
    loginLoading.value = true;
    try {
      return await finalizeLoginSuccess(endpoint, tokens);
    } catch {
      if (TokenStorage.getToken(endpoint) === tokens.accessToken) {
        TokenStorage.clearToken(endpoint);
        if (accessStore.accessToken === tokens.accessToken) {
          accessStore.setAccessToken(null);
          accessStore.setRefreshToken(null);
          userStore.setUserInfo(null);
        }
      }
      return null;
    } finally {
      loginLoading.value = false;
    }
  }

  /**
   * Logout / 登出
   * @param redirect Whether to redirect to login page / 是否重定向到登录页
   * @param endpoint Endpoint type (optional) / 指定端类型
   */
  async function logout(redirect: boolean = true, endpoint?: ApiEndpoint) {
    const ep = endpoint || currentEndpoint.value;
    const api = getAuthApi(ep);
    const loginPath = LOGIN_PATHS[ep];
    const userHomePath = normalizeEndpointNavigationPath(
      HOME_PATHS.user,
      'user',
    );
    const tabbarStore = useTabbarStore();

    try {
      await api.logout();
    } catch {
      // Ignore errors / 忽略错误
    }

    // Disconnect Socket.IO first (must happen before clearing token) / 先断开 Socket.IO
    try {
      const { useSocketIOStore } = await import('./socketio');
      const { useNotificationStore } = await import('./notification');
      const { usePresenceStore } = await import('./presence');
      const socketIOStore = useSocketIOStore();
      socketIOStore.$reset();
      useNotificationStore().$reset();
      usePresenceStore().$reset();
    } catch {
      // Silent / 静默
    }

    // Clear all tabs (reset to empty) / 清除所有标签页
    tabbarStore.$patch({ tabs: [], cachedTabs: new Set() });
    // Clear all tabbar persisted data from sessionStorage / 清除 tabbar 持久化数据
    clearPersistedTabbarStorage();

    // Clear only current endpoint's token (doesn't affect others) / 仅清除当前端 Token
    TokenStorage.clearToken(ep);

    // Clear accessStore token (current endpoint) / 清除 accessStore Token
    accessStore.setAccessToken(null);
    accessStore.setRefreshToken(null);
    accessStore.setLoginExpired(false);

    // Reset user info and permission state / 重置用户信息和权限状态
    accessStore.setAccessMenus([]);
    accessStore.setAccessRoutes([]);
    accessStore.setAccessCodes([]);
    accessStore.setIsAccessChecked(false);
    userStore.setUserInfo(null);

    // Clear preference cache / 清除偏好缓存
    const preferenceStore = useUserPreferenceStore();
    preferenceStore.clearPreferences();

    if (ep === 'user') {
      await router.replace({
        path: userHomePath,
        query: {},
      });
      return;
    }

    await router.replace({
      path: loginPath,
      query: redirect
        ? {
            redirect: normalizeEndpointNavigationPath(
              router.currentRoute.value.fullPath,
              ep,
            ),
          }
        : {},
    });
  }

  /**
   * Fetch user info / 获取用户信息
   * @param endpoint Endpoint type (optional) / 指定端类型
   */
  async function fetchUserInfo(endpoint?: ApiEndpoint) {
    const ep = endpoint || currentEndpoint.value;
    const api = getAuthApi(ep);
    const userInfo = await api.getUserInfo();
    const endpointHomePath = normalizeEndpointNavigationPath(
      userInfo?.homePath,
      ep,
    );
    const normalizedUserInfo = {
      ...userInfo,
      homePath: endpointHomePath,
    };

    // Tenant: check plan status, warn if no plan / 企业端：检查套餐状态
    if (
      ep === 'tenant' &&
      normalizedUserInfo &&
      'hasPlan' in normalizedUserInfo &&
      !normalizedUserInfo.hasPlan
    ) {
      notification.warning({
        description: $t('tenant.common.noPlanDesc'),
        duration: 0,
        message: $t('tenant.common.noPlan'),
      });
    }

    // Convert to Vben UserInfo format / 转换为 vben UserInfo 格式
    const vbenUserInfo = buildVbenUserInfo(
      normalizedUserInfo,
      ep,
      accessStore.accessToken || '',
    );

    userStore.setUserInfo(vbenUserInfo);

    // Set permission codes only when the endpoint explicitly returns them. / 仅在接口明确返回权限码时覆盖权限快照。
    if (Array.isArray(normalizedUserInfo?.permissions)) {
      accessStore.setAccessCodes(normalizedUserInfo.permissions);
    }

    return normalizedUserInfo;
  }

  /**
   * Refresh token / 刷新 Token
   * @param endpoint Endpoint type (optional) / 指定端类型
   */
  async function refreshToken(endpoint?: ApiEndpoint) {
    return refreshEndpointToken(endpoint || currentEndpoint.value);
  }

  // ============================================================
  // Token state queries (for route guard & impersonate login)
  // Token 状态查询（供路由守卫和一键登录使用）
  // ============================================================

  /**
   * Get access token for specified endpoint / 获取指定端的 Access Token
   * @param endpoint Endpoint type / 端类型
   */
  function getToken(endpoint?: ApiEndpoint): null | string {
    const ep = endpoint || currentEndpoint.value;
    return TokenStorage.getToken(ep);
  }

  /**
   * Check if endpoint is authenticated (has valid token) / 检查指定端是否已认证
   * @param endpoint Endpoint type / 端类型
   */
  function isAuthenticated(endpoint?: ApiEndpoint): boolean {
    const ep = endpoint || currentEndpoint.value;
    return TokenStorage.hasToken(ep);
  }

  /**
   * Get all authenticated endpoints / 获取所有已认证的端
   */
  function getAuthenticatedEndpoints(): ApiEndpoint[] {
    return TokenStorage.getAuthenticatedEndpoints();
  }

  function $reset() {
    loginLoading.value = false;
  }

  return {
    $reset,
    authLogin,
    authCodeLogin,
    completeProviderLogin,
    currentEndpoint,
    currentHomePath,
    currentLoginPath,
    fetchUserInfo,
    getAuthApi,
    getAuthenticatedEndpoints,
    getToken,
    isAuthenticated,
    loginLoading,
    logout,
    refreshToken,
  };
});
