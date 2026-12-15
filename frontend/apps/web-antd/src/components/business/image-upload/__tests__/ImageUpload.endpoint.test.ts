// @vitest-environment happy-dom
import { shallowMount } from '@vue/test-utils';
import { afterEach, describe, expect, it, vi } from 'vitest';

import ImageUpload from '../ImageUpload.vue';

vi.mock('#/api/user/attachment', () => ({ smartUploadFile: vi.fn() }));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));

afterEach(() => window.history.replaceState({}, '', '/'));

describe('ImageUpload endpoint isolation', () => {
  it('uses FilePicker on platform and tenant routes', () => {
    for (const path of ['/admin/profile', '/tenant/profile']) {
      window.history.replaceState({}, '', path);
      const wrapper = shallowMount(ImageUpload);
      expect(wrapper.findComponent({ name: 'FilePicker' }).exists()).toBe(true);
      wrapper.unmount();
    }
  });

  it('keeps the user upload entry without FilePicker', () => {
    window.history.replaceState({}, '', '/user/profile');
    const wrapper = shallowMount(ImageUpload);
    expect(wrapper.findComponent({ name: 'FilePicker' }).exists()).toBe(false);
    expect((wrapper.vm as unknown as { resolvedEndpoint: string }).resolvedEndpoint).toBe('user');
  });
});
