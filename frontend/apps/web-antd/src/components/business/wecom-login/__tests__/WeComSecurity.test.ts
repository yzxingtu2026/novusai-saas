// @vitest-environment happy-dom
// Test type: behavioral
import { flushPromises, mount } from '@vue/test-utils';
import { createMemoryHistory, createRouter } from 'vue-router';

import { afterEach, expect, it, vi } from 'vitest';

import WeComSecurity from '../WeComSecurity.vue';

vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('#/locales/runtime-locale', () => ({
  resolveRuntimeLocale: () => 'zh-CN',
}));
vi.mock('#/store/shared/token-storage', () => ({
  TokenStorage: { getToken: () => 'fixture-token' },
}));

const EMPTY_VIEW = { template: '<main />' };

async function open(
  path: string,
  { available, status }: { available: boolean; status: number },
) {
  const binding = vi.fn().mockImplementation(async () => ({
    ok: status === 200,
    status,
    json: async () => ({ code: 0, data: { bound: false } }),
  }));
  vi.stubGlobal('fetch', (path: string) =>
    path === '/tenant/login-provider/binding'
      ? binding()
      : Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({ code: 0, data: { available } }),
        }),
  );
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ component: EMPTY_VIEW, path: '/tenant/profile' }],
  });
  await router.push(path);
  const wrapper = mount(WeComSecurity, {
    global: { plugins: [router] },
    props: { side: 'tenant' },
  });
  await flushPromises();
  return { binding, wrapper };
}

afterEach(() => vi.unstubAllGlobals());

it('explains why an assigned but disabled app has no binding action', async () => {
  const { wrapper } = await open('/tenant/profile?tab=password', {
    available: false,
    status: 200,
  });
  expect(wrapper.get('[role="alert"]').text()).toBe(
    'shared.wecomLogin.bindingUnavailable',
  );
  expect(wrapper.find('input[type="password"]').exists()).toBe(false);
  wrapper.unmount();
});

it('directs a rejected administrator session to sign in without showing a binding form', async () => {
  const { wrapper } = await open('/tenant/profile?tab=password', {
    available: true,
    status: 401,
  });
  expect(wrapper.get('[role="alert"]').text()).toBe(
    'shared.wecomLogin.signInRequired',
  );
  expect(wrapper.find('form').exists()).toBe(false);
  wrapper.unmount();
});

it('lets an administrator retry a temporary binding status failure', async () => {
  const { binding, wrapper } = await open('/tenant/profile?tab=password', {
    available: true,
    status: 503,
  });
  expect(wrapper.get('[role="alert"]').text()).toContain(
    'shared.wecomLogin.loadSecurityFailed',
  );
  binding.mockResolvedValueOnce({
    ok: true,
    status: 200,
    json: async () => ({ code: 0, data: { bound: false } }),
  });
  await wrapper.get('button').trigger('click');
  await flushPromises();
  expect(wrapper.find('[role="alert"]').exists()).toBe(false);
  expect(wrapper.get('label[for="wecom-current-password"]').text()).toBe(
    'shared.wecomLogin.password',
  );
  expect(wrapper.get('input#wecom-current-password').attributes('type')).toBe(
    'password',
  );
  wrapper.unmount();
});
