// @vitest-environment happy-dom
// Test type: behavioral
import { flushPromises, mount } from '@vue/test-utils';
import { createMemoryHistory, createRouter } from 'vue-router';

import { Modal } from 'ant-design-vue';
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
  {
    available,
    bound = false,
    status,
  }: { available: boolean; bound?: boolean; status: number },
) {
  const binding = vi.fn().mockImplementation(async () => ({
    ok: status === 200,
    status,
    json: async () => ({ code: 0, data: { bound } }),
  }));
  const start = vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => ({ code: 0, data: { authorize_url: 'invalid' } }),
  });
  const unbind = vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => ({ code: 0, data: { bound: false } }),
  });
  vi.stubGlobal('fetch', (path: string, options?: RequestInit) => {
    if (path === '/tenant/login-provider/binding') {
      return options?.method === 'DELETE' ? unbind(path, options) : binding();
    }
    if (path === '/tenant/login-provider/binding/start')
      return start(path, options);
    return Promise.resolve({
      ok: true,
      status: 200,
      json: async () => ({ code: 0, data: { available } }),
    });
  });
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ component: EMPTY_VIEW, path: '/tenant/profile' }],
  });
  await router.push(path);
  const wrapper = mount(WeComSecurity, {
    attachTo: document.body,
    global: { plugins: [router] },
    props: { side: 'tenant' },
  });
  await flushPromises();
  return { binding, start, unbind, wrapper };
}

afterEach(() => {
  Modal.destroyAll();
  vi.unstubAllGlobals();
});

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

it('submits a manually entered password from the native form', async () => {
  const { start, wrapper } = await open('/tenant/profile?tab=password', {
    available: true,
    status: 200,
  });
  await wrapper.get('input[type="password"]').setValue('typed password');
  wrapper
    .get('form')
    .element.dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true }),
    );
  await flushPromises();
  expect(start).toHaveBeenCalledOnce();
  expect(JSON.parse(String(start.mock.calls[0]?.[1]?.body))).toEqual({
    password: 'typed password',
  });
  expect(wrapper.get('input[type="password"]').element).toHaveProperty(
    'value',
    '',
  );
  wrapper.unmount();
});

it('reads DOM autofill on Enter and blocks empty submissions', async () => {
  const { start, wrapper } = await open('/tenant/profile?tab=password', {
    available: true,
    status: 200,
  });
  const input = wrapper.get('input[type="password"]')
    .element as HTMLInputElement;
  const form = wrapper.get('form').element;
  form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  await flushPromises();
  expect(start).not.toHaveBeenCalled();
  expect(document.activeElement).toBe(input);

  input.value = 'autofilled password';
  form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  await flushPromises();
  expect(start).toHaveBeenCalledOnce();
  expect(JSON.parse(String(start.mock.calls[0]?.[1]?.body))).toEqual({
    password: 'autofilled password',
  });
  expect(input.value).toBe('');
  wrapper.unmount();
});

it('uses the native password value for unbinding only after confirmation', async () => {
  const { unbind, wrapper } = await open('/tenant/profile?tab=password', {
    available: true,
    bound: true,
    status: 200,
  });
  const input = wrapper.get('input[type="password"]')
    .element as HTMLInputElement;
  input.value = 'autofilled unbind password';
  await wrapper.get('button[type="button"]').trigger('click');
  await flushPromises();
  expect(unbind).not.toHaveBeenCalled();
  const confirm = document.querySelector<HTMLButtonElement>(
    '.ant-modal-confirm-btns .ant-btn-primary',
  );
  expect(confirm).not.toBeNull();
  confirm?.click();
  await flushPromises();
  expect(unbind).toHaveBeenCalledOnce();
  expect(JSON.parse(String(unbind.mock.calls[0]?.[1]?.body))).toEqual({
    password: 'autofilled unbind password',
  });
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
