// @vitest-environment happy-dom
// Test type: behavioral. Uses the real Vue Router and file-picker composable.
import type { UnwrapRef } from 'vue';

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { defineComponent } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useFilePickerCore } from '../use-file-picker-core';

const api = vi.hoisted(() => ({
  adminList: vi.fn(),
  adminRules: vi.fn(),
  adminUpload: vi.fn(),
  tenantList: vi.fn(),
  tenantRules: vi.fn(),
  tenantUpload: vi.fn(),
}));

vi.mock('#/api/admin/attachment', () => ({
  batchUploadAttachmentsApi: vi.fn(),
  getAttachmentListApi: api.adminList,
  getUploadRulesApi: api.adminRules,
  smartUploadFile: api.adminUpload,
}));
vi.mock('#/api/tenant/attachment', () => ({
  batchUploadAttachmentsApi: vi.fn(),
  getAttachmentListApi: api.tenantList,
  getUploadRulesApi: api.tenantRules,
  smartUploadFile: api.tenantUpload,
}));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('#/utils/image', () => ({ getAttachmentUrl: vi.fn() }));
vi.mock('@vben/common-ui', async () => {
  const vue = await vi.importActual<typeof import('vue')>('vue');
  return {
    useVbenModal: () => [
      vue.defineComponent({ render: () => null }),
      { close: vi.fn(), getData: () => null },
    ],
  };
});

enableAutoUnmount(afterEach);

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState({}, '', '/');
  api.adminList.mockResolvedValue({ items: [], total: 0 });
  api.tenantList.mockResolvedValue({ items: [], total: 0 });
  api.adminRules.mockResolvedValue({ supported_visibilities: ['private'] });
  api.tenantRules.mockResolvedValue({ supported_visibilities: ['public'] });
  api.adminUpload.mockImplementation(() => new Promise(() => {}));
  api.tenantUpload.mockImplementation(() => new Promise(() => {}));
});

async function open(path: string, endpoint?: 'admin' | 'tenant') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: '/:pathMatch(.*)*',
        component: defineComponent({ render: () => null }),
      },
    ],
  });
  await router.push(path);
  await router.isReady();
  const wrapper = mount(
    defineComponent({
      setup() {
        return useFilePickerCore({
          onSelect: vi.fn(),
          props: {
            accept: '*',
            endpoint,
            imageOnly: false,
            maxConcurrency: 1,
            maxCount: 1,
            maxFileSize: 1024,
            maxRetries: 0,
            multiple: false,
            uploadVisibilityOptions: false,
            visibility: 'private',
          },
        });
      },
      render: () => null,
    }),
    { global: { plugins: [router] } },
  );
  return {
    router,
    vm: wrapper.vm as unknown as UnwrapRef<
      ReturnType<typeof useFilePickerCore>
    >,
  };
}

describe('file-picker route endpoint', () => {
  it.each([
    ['/admin/system/configs', 'admin'],
    ['/tenant/system-mgmt/configs', 'tenant'],
  ] as const)(
    'uses the normal %s route for list, rules and upload',
    async (path, side) => {
      const { vm } = await open(path);
      await vm.loadFiles();
      await vm.loadUploadRules();
      expect(vm.resolvedEndpoint).toBe(side);
      expect(api.adminList).toHaveBeenCalledTimes(side === 'admin' ? 1 : 0);
      expect(api.adminRules).toHaveBeenCalledTimes(side === 'admin' ? 1 : 0);
      expect(api.tenantList).toHaveBeenCalledTimes(side === 'tenant' ? 1 : 0);
      expect(api.tenantRules).toHaveBeenCalledTimes(side === 'tenant' ? 1 : 0);
      const file = new File(['x'], 'route.png', { type: 'image/png' });
      vm.handleCustomUpload({ file });
      expect(api.adminUpload).toHaveBeenCalledTimes(side === 'admin' ? 1 : 0);
      expect(api.tenantUpload).toHaveBeenCalledTimes(side === 'tenant' ? 1 : 0);
      const upload = side === 'admin' ? api.adminUpload : api.tenantUpload;
      expect(upload.mock.calls[0]?.[0]).toMatchObject({
        file,
        visibility: side === 'tenant' ? 'public' : 'private',
      });
    },
  );

  it('reads the new side and invalidates cached rules after a route change', async () => {
    const { router, vm } = await open('/admin/system/configs');
    await vm.loadFiles();
    await vm.loadUploadRules();
    expect(vm.supportedUploadVisibilities).toEqual(['private']);

    await router.push('/tenant/system-mgmt/configs');
    await vm.loadFiles();
    await vm.loadUploadRules();
    expect(vm.resolvedEndpoint).toBe('tenant');
    expect(vm.supportedUploadVisibilities).toEqual(['public']);
    expect(api.adminList).toHaveBeenCalledOnce();
    expect(api.adminRules).toHaveBeenCalledOnce();
    expect(api.tenantList).toHaveBeenCalledOnce();
    expect(api.tenantRules).toHaveBeenCalledOnce();
    vm.handleCustomUpload({ file: new File(['x'], 'tenant.png') });
    expect(api.tenantUpload).toHaveBeenCalledOnce();
    expect(api.adminUpload).not.toHaveBeenCalled();
  });

  it('ignores the old side rules response after navigation', async () => {
    let resolveAdmin:
      | ((value: { supported_visibilities: string[] }) => void)
      | undefined;
    api.adminRules.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveAdmin = resolve;
        }),
    );
    const { router, vm } = await open('/admin/system/configs');
    const oldRules = vm.loadUploadRules();
    await router.push('/tenant/system-mgmt/configs');
    await vm.loadUploadRules();
    if (!resolveAdmin) throw new Error('Expected the admin rules request');
    resolveAdmin({ supported_visibilities: ['private'] });
    await oldRules;
    await flushPromises();
    expect(vm.supportedUploadVisibilities).toEqual(['public']);
    expect(api.adminRules).toHaveBeenCalledOnce();
    expect(api.tenantRules).toHaveBeenCalledOnce();
  });

  it.each(['admin', 'tenant'] as const)(
    'keeps the explicit %s endpoint during route changes',
    async (endpoint) => {
      const { router, vm } = await open('/admin/system/configs', endpoint);
      await vm.loadFiles();
      await router.push('/tenant/system-mgmt/configs');
      await vm.loadFiles();
      await vm.loadUploadRules();
      expect(vm.resolvedEndpoint).toBe(endpoint);
      expect(api.adminList).toHaveBeenCalledTimes(endpoint === 'admin' ? 2 : 0);
      expect(api.tenantList).toHaveBeenCalledTimes(
        endpoint === 'tenant' ? 2 : 0,
      );
      expect(api.adminRules).toHaveBeenCalledTimes(
        endpoint === 'admin' ? 1 : 0,
      );
      expect(api.tenantRules).toHaveBeenCalledTimes(
        endpoint === 'tenant' ? 1 : 0,
      );
      vm.handleCustomUpload({ file: new File(['x'], 'explicit.png') });
      expect(api.adminUpload).toHaveBeenCalledTimes(
        endpoint === 'admin' ? 1 : 0,
      );
      expect(api.tenantUpload).toHaveBeenCalledTimes(
        endpoint === 'tenant' ? 1 : 0,
      );
    },
  );
});
