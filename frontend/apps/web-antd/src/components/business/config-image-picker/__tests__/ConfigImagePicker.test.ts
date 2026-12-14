/* eslint-disable vue/one-component-per-file */
// Test type: behavioral
import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent, nextTick } from 'vue';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import ConfigImagePicker from '../ConfigImagePicker.vue';

const mocks = vi.hoisted(() => ({
  openPicker: vi.fn(),
  route: { path: '/tenant/system/configs' },
  admin: vi.fn(),
  tenant: vi.fn(),
}));

vi.mock('vue-router', () => ({ useRoute: () => mocks.route }));
vi.mock('#/api/admin/attachment', () => ({
  getAttachmentPreviewUrlApi: mocks.admin,
}));
vi.mock('#/api/tenant/attachment', () => ({
  getAttachmentPreviewUrlApi: mocks.tenant,
}));
vi.mock('#/utils/api-url', () => ({ getAppApiUrl: () => '' }));

vi.mock('@vben/icons', () => ({
  IconifyIcon: defineComponent({ template: '<span />' }),
}));

vi.mock('ant-design-vue', async (importOriginal) => {
  const { Image } = await importOriginal<typeof import('ant-design-vue')>();
  return {
    Button: defineComponent({
      template: '<button><slot name="icon" /><slot /></button>',
    }),
    Form: {
      ItemRest: defineComponent({ template: '<div><slot /></div>' }),
    },
    Image,
  };
});

vi.mock('#/components/business/file-picker', () => ({
  FilePicker: defineComponent({
    name: 'FilePickerStub',
    emits: ['select'],
    setup(_, { expose }) {
      expose({ open: mocks.openPicker });
      return () => null;
    },
  }),
}));

vi.mock('#/locales', () => ({ $t: (key: string) => key }));
const cleanups: Array<() => void> = [];

describe('configImagePicker', () => {
  beforeEach(() => {
    mocks.openPicker.mockClear();
    mocks.route.path = '/tenant/system/configs';
    mocks.admin
      .mockReset()
      .mockResolvedValue({ url: '/authorized/admin?token=abc' });
    mocks.tenant
      .mockReset()
      .mockResolvedValue({ url: '/authorized/tenant?token=def' });
  });

  afterEach(() => {
    for (const cleanup of cleanups.splice(0)) cleanup();
  });

  it.each([
    ['admin', 'site_logo', 'platform'],
    ['admin', 'site_favicon', 'platform'],
    ['admin', 'logo_dark', 'platform'],
    ['tenant', 'tenant_logo', 'tenant'],
    ['tenant', 'tenant_logo_dark', 'tenant'],
    ['tenant', 'tenant_favicon', 'tenant'],
    ['tenant', 'tenant_login_bg', 'tenant'],
  ])(
    'uses the saved %s %s without attachment preview permission',
    async (endpoint, savedKey, scope) => {
      mocks.route.path = `/${endpoint}/settings`;
      const wrapper = mount(ConfigImagePicker, {
        props: { modelValue: '26', savedKey },
      });
      cleanups.push(() => wrapper.unmount());
      const url = `/api/public/${scope}/brand-images/26`;
      expect(wrapper.get('img').attributes('src')).toBe(url);
      expect(wrapper.findComponent({ name: 'AImage' }).exists()).toBe(false);
      await wrapper.get('img').trigger('click');
      expect(wrapper.getComponent({ name: 'AImage' }).props('src')).toBe(url);
      await flushPromises();
      const close = document.body.querySelector<HTMLElement>(
        '.ant-image-preview-operations-operation',
      );
      expect(close).not.toBeNull();
      close?.click();
      await nextTick();
      expect(wrapper.findComponent({ name: 'AImage' }).exists()).toBe(false);
      expect(mocks.tenant).not.toHaveBeenCalled();
      expect(mocks.admin).not.toHaveBeenCalled();
    },
  );

  it('keeps signed picker URLs out of the submitted model and switches to the saved entry', async () => {
    const wrapper = mount(ConfigImagePicker, {
      props: { modelValue: '26', savedKey: 'tenant_logo' },
    });
    cleanups.push(() => wrapper.unmount());
    await wrapper.get('img').trigger('click');
    await wrapper.findAll('button').at(-1)?.trigger('click');
    expect(mocks.openPicker).toHaveBeenCalledOnce();
    const signed = 'https://cdn.example/selected?e=1&token=signed';
    wrapper
      .getComponent({ name: 'FilePickerStub' })
      .vm.$emit('select', [{ id: 27, previewUrl: signed }]);
    expect(wrapper.emitted('update:modelValue')).toEqual([['27']]);
    await wrapper.setProps({ modelValue: '27', savedKey: undefined });
    expect(wrapper.findComponent({ name: 'AImage' }).exists()).toBe(false);
    expect(wrapper.get('img').attributes('src')).toBe(signed);
    await wrapper.get('img').trigger('click');
    expect(wrapper.getComponent({ name: 'AImage' }).props('src')).toBe(signed);
    await wrapper.setProps({ savedKey: 'tenant_logo' });
    expect(wrapper.get('img').attributes('src')).toBe(
      '/api/public/tenant/brand-images/27',
    );
    expect(mocks.tenant).not.toHaveBeenCalled();
    await wrapper.setProps({ modelValue: '' });
    expect(wrapper.find('img').exists()).toBe(false);
  });

  it('retries a failed preview once through the current endpoint and stops on denial', async () => {
    const wrapper = mount(ConfigImagePicker, {
      props: { modelValue: '26', savedKey: 'tenant_logo_dark' },
    });
    cleanups.push(() => wrapper.unmount());
    await wrapper.get('img').trigger('error');
    await flushPromises();
    expect(wrapper.get('img').attributes('src')).toBe(
      '/authorized/tenant?token=def',
    );
    await wrapper.get('img').trigger('error');
    expect(wrapper.find('img').exists()).toBe(false);
    expect(mocks.tenant).toHaveBeenCalledOnce();
    mocks.tenant.mockRejectedValueOnce(new Error('denied'));
    await wrapper.setProps({ modelValue: '27', savedKey: undefined });
    await flushPromises();
    expect(wrapper.find('img').exists()).toBe(false);
    expect(mocks.admin).not.toHaveBeenCalled();
  });

  it('uses only admin previews for ordinary or wrong-scope settings, ignoring obsolete responses', async () => {
    mocks.route.path = '/admin/plugins';
    let finish!: (result: { url: string }) => void;
    mocks.admin.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    const wrapper = mount(ConfigImagePicker, {
      props: { modelValue: '26', savedKey: 'tenant_logo' },
    });
    cleanups.push(() => wrapper.unmount());
    await wrapper.setProps({ modelValue: '27', savedKey: 'plugin_image' });
    await flushPromises();
    expect(mocks.admin.mock.calls.map(([id]) => id)).toEqual([26, 27]);
    expect(mocks.tenant).not.toHaveBeenCalled();
    finish({ url: '/stale?token=old' });
    await flushPromises();
    expect(wrapper.get('img').attributes('src')).toBe(
      '/authorized/admin?token=abc',
    );
    await wrapper.setProps({ modelValue: 'javascript:alert(1)' });
    expect(wrapper.find('img').exists()).toBe(false);
    expect(mocks.admin).toHaveBeenCalledTimes(2);
  });
});
