/* eslint-disable vue/one-component-per-file */
// Test type: behavioral
import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent, nextTick } from 'vue';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import ConfigImagePicker from '../ConfigImagePicker.vue';

const mocks = vi.hoisted(() => ({
  openPicker: vi.fn(),
  toAttachmentImageUrl: vi.fn((value: string, options?: { preset?: string }) =>
    value
      ? `/image/${value}${options?.preset ? `?p=${options.preset}` : ''}`
      : '',
  ),
}));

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
vi.mock('#/utils/image', () => ({
  toAttachmentImageUrl: mocks.toAttachmentImageUrl,
}));

const cleanups: Array<() => void> = [];

describe('configImagePicker', () => {
  beforeEach(() => {
    mocks.openPicker.mockClear();
    mocks.toAttachmentImageUrl.mockClear();
  });

  afterEach(() => {
    for (const cleanup of cleanups.splice(0)) cleanup();
  });

  it('loads only the medium thumbnail until preview opens and keeps file selection working', async () => {
    const wrapper = mount(ConfigImagePicker, { props: { modelValue: '26' } });
    cleanups.push(() => wrapper.unmount());

    expect(wrapper.find('img').attributes('src')).toBe('/image/26?p=medium');
    expect(wrapper.findComponent({ name: 'AImage' }).exists()).toBe(false);
    expect(mocks.toAttachmentImageUrl).toHaveBeenCalledWith('26', {
      preset: 'medium',
    });
    expect(mocks.toAttachmentImageUrl).not.toHaveBeenCalledWith('26');

    await wrapper.find('img').trigger('click');
    expect(wrapper.findComponent({ name: 'AImage' }).props('src')).toBe(
      '/image/26',
    );
    expect(mocks.toAttachmentImageUrl).toHaveBeenCalledWith('26');

    const preview = wrapper.findComponent({ name: 'AImage' });
    await flushPromises();
    const close = document.body.querySelector<HTMLElement>(
      '.ant-image-preview-operations-operation',
    );
    expect(close).not.toBeNull();
    close?.click();
    await nextTick();
    expect(wrapper.findComponent({ name: 'AImage' }).exists()).toBe(false);

    await wrapper.find('img').trigger('click');
    const reopened = wrapper.getComponent({ name: 'AImage' });
    expect(reopened.vm).not.toBe(preview.vm);
    expect(reopened.props('src')).toBe('/image/26');
    await flushPromises();
    document.body
      .querySelector<HTMLElement>('.ant-image-preview-operations-operation')
      ?.click();
    await nextTick();
    expect(wrapper.findComponent({ name: 'AImage' }).exists()).toBe(false);

    const selectButton = wrapper.findAll('button').at(-1);
    expect(selectButton).toBeDefined();
    await selectButton?.trigger('click');
    expect(mocks.openPicker).toHaveBeenCalledOnce();
    wrapper
      .findComponent({ name: 'FilePickerStub' })
      .vm.$emit('select', [{ id: 27 }]);
    expect(wrapper.emitted('update:modelValue')).toEqual([['27']]);

    await wrapper.setProps({ modelValue: '27' });
    expect(wrapper.find('img').attributes('src')).toBe('/image/27?p=medium');
    expect(mocks.toAttachmentImageUrl).not.toHaveBeenCalledWith('27');
  });

  it('allows retrying the original after its image request fails', async () => {
    const wrapper = mount(ConfigImagePicker, { props: { modelValue: '26' } });
    cleanups.push(() => wrapper.unmount());

    await wrapper.get('img').trigger('click');
    const failed = wrapper.getComponent({ name: 'AImage' });
    await failed.get('img').trigger('error');
    await flushPromises();

    expect(wrapper.findComponent({ name: 'AImage' }).exists()).toBe(false);
    await wrapper.get('img').trigger('click');
    const retried = wrapper.getComponent({ name: 'AImage' });
    expect(retried.vm).not.toBe(failed.vm);
    expect(retried.props('src')).toBe('/image/26');
    expect(retried.props('preview').visible).toBe(true);
  });

  it('closes an open preview before a changed or cleared value can load another original', async () => {
    const wrapper = mount(ConfigImagePicker, { props: { modelValue: '26' } });
    cleanups.push(() => wrapper.unmount());

    await wrapper.get('img').trigger('click');
    expect(wrapper.getComponent({ name: 'AImage' }).props('src')).toBe(
      '/image/26',
    );
    await wrapper.setProps({ modelValue: '27' });
    expect(wrapper.findComponent({ name: 'AImage' }).exists()).toBe(false);
    expect(wrapper.get('img').attributes('src')).toBe('/image/27?p=medium');
    expect(mocks.toAttachmentImageUrl).not.toHaveBeenCalledWith('27');

    await wrapper.get('img').trigger('click');
    await wrapper.setProps({ modelValue: '' });
    expect(wrapper.findComponent({ name: 'AImage' }).exists()).toBe(false);
    expect(wrapper.find('img').exists()).toBe(false);
    await wrapper.setProps({ modelValue: '28' });
    expect(wrapper.get('img').attributes('src')).toBe('/image/28?p=medium');
    expect(wrapper.findComponent({ name: 'AImage' }).exists()).toBe(false);
    expect(mocks.toAttachmentImageUrl).not.toHaveBeenCalledWith('28');
  });
});
