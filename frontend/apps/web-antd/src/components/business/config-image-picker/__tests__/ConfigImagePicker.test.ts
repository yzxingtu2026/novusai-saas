/* eslint-disable vue/one-component-per-file */
// Test type: behavioral
import { mount } from '@vue/test-utils';
import { defineComponent, nextTick } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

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

vi.mock('ant-design-vue', () => ({
  Button: defineComponent({
    template: '<button><slot name="icon" /><slot /></button>',
  }),
  Form: {
    ItemRest: defineComponent({ template: '<div><slot /></div>' }),
  },
  Image: defineComponent({
    name: 'ImageStub',
    props: {
      src: { type: String, default: '' },
      preview: { type: Object, default: () => ({}) },
    },
    template: '<img :src="src" />',
  }),
}));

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

describe('configImagePicker', () => {
  beforeEach(() => {
    mocks.openPicker.mockClear();
    mocks.toAttachmentImageUrl.mockClear();
  });

  it('loads only the medium thumbnail until preview opens and keeps file selection working', async () => {
    const wrapper = mount(ConfigImagePicker, { props: { modelValue: '26' } });

    expect(wrapper.find('img').attributes('src')).toBe('/image/26?p=medium');
    expect(wrapper.findComponent({ name: 'ImageStub' }).exists()).toBe(false);
    expect(mocks.toAttachmentImageUrl).toHaveBeenCalledWith('26', {
      preset: 'medium',
    });
    expect(mocks.toAttachmentImageUrl).not.toHaveBeenCalledWith('26');

    await wrapper.find('img').trigger('click');
    expect(wrapper.findComponent({ name: 'ImageStub' }).props('src')).toBe(
      '/image/26',
    );
    expect(mocks.toAttachmentImageUrl).toHaveBeenCalledWith('26');

    const preview = wrapper.findComponent({ name: 'ImageStub' });
    preview.props('preview').onVisibleChange(false);
    await nextTick();
    expect(wrapper.findComponent({ name: 'ImageStub' }).exists()).toBe(false);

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
});
