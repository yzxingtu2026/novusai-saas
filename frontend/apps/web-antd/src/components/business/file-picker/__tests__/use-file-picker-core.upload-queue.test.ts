import type { UnwrapRef } from 'vue';

import type { FilePickerProps, UploadTask } from '../types';

import type { AttachmentInfo } from '#/types/attachment';

// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent } from 'vue';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FILE_PICKER_BATCH_SIZE_THRESHOLD } from '../file-picker-contracts';
import { useFilePickerCore } from '../use-file-picker-core';

// Queue cases pass explicit endpoints. The routing suite uses a real router.
vi.mock('vue-router', () => ({ useRoute: () => ({ path: '/admin' }) }));

const mockAdminApi = vi.hoisted(() => ({
  batchUploadAttachmentsApi: vi.fn(),
  getAttachmentListApi: vi.fn(),
  getUploadRulesApi: vi.fn(),
  smartUploadFile: vi.fn(),
}));

const mockTenantApi = vi.hoisted(() => ({
  batchUploadAttachmentsApi: vi.fn(),
  getAttachmentListApi: vi.fn(),
  getUploadRulesApi: vi.fn(),
  smartUploadFile: vi.fn(),
}));

const mockModalApi = vi.hoisted(() => ({
  close: vi.fn(),
  getData: vi.fn(() => ({})),
}));
const modalLifecycle = vi.hoisted(() => ({
  onOpenChange: undefined as ((isOpen: boolean) => void) | undefined,
}));

vi.mock('#/api/admin/attachment', () => ({
  batchUploadAttachmentsApi: mockAdminApi.batchUploadAttachmentsApi,
  getAttachmentListApi: mockAdminApi.getAttachmentListApi,
  getUploadRulesApi: mockAdminApi.getUploadRulesApi,
  smartUploadFile: mockAdminApi.smartUploadFile,
}));

vi.mock('#/api/tenant/attachment', () => ({
  batchUploadAttachmentsApi: mockTenantApi.batchUploadAttachmentsApi,
  getAttachmentListApi: mockTenantApi.getAttachmentListApi,
  getUploadRulesApi: mockTenantApi.getUploadRulesApi,
  smartUploadFile: mockTenantApi.smartUploadFile,
}));

vi.mock('#/locales', () => ({
  $t: (key: string) => key,
}));

vi.mock('#/utils/image', () => ({
  getAttachmentUrl: vi.fn(() => 'preview-url'),
}));

vi.mock('ant-design-vue', () => ({
  message: {
    error: vi.fn(),
    warning: vi.fn(),
  },
}));

vi.mock('@vben/common-ui', async () => {
  const vue = await vi.importActual<typeof import('vue')>('vue');
  return {
    useVbenModal: (options: { onOpenChange: (isOpen: boolean) => void }) => {
      modalLifecycle.onOpenChange = options.onOpenChange;
      return [vue.defineComponent({ render: () => null }), mockModalApi];
    },
  };
});

type FilePickerVm = UnwrapRef<ReturnType<typeof useFilePickerCore>>;

const BASE_PROPS: Pick<FilePickerProps, 'endpoint'> &
  Required<
    Omit<
      FilePickerProps,
      | 'businessType'
      | 'endpoint'
      | 'localOnly'
      | 'selectionVisibility'
      | 'tenantId'
    >
  > = {
  accept: '',
  endpoint: 'admin',
  imageOnly: false,
  maxConcurrency: 2,
  maxCount: 3,
  maxFileSize: 20 * 1024 * 1024,
  maxRetries: 0,
  multiple: true,
  uploadVisibilityOptions: false,
  visibility: 'private',
};

function createFile(
  name: string,
  size: number,
  type = 'application/octet-stream',
) {
  const file = new File(['x'], name, { type });
  Object.defineProperty(file, 'size', { value: size });
  return file;
}

function createDropEvent(files: File[]) {
  return {
    preventDefault: vi.fn(),
    stopPropagation: vi.fn(),
    dataTransfer: {
      files,
    },
  } as unknown as DragEvent;
}

function createTask(name: string, status: UploadTask['status']): UploadTask {
  const file = createFile(name, 128);
  return {
    uid: `${name}-${status}`,
    file,
    name,
    size: file.size,
    visibility: 'private',
    status,
    percent: status === 'success' ? 100 : 0,
    retryCount: 0,
    error: status === 'error' ? 'boom' : undefined,
  };
}

function mountHarness(props: Partial<FilePickerProps> = {}) {
  const onSelect = vi.fn();
  const wrapper = mount(
    defineComponent({
      name: 'FilePickerCoreHarness',
      setup() {
        return useFilePickerCore({
          onSelect,
          props: {
            ...BASE_PROPS,
            ...props,
          },
        });
      },
      render: () => null,
    }),
  );

  return {
    vm: wrapper.vm as unknown as FilePickerVm,
    onSelect,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  mockAdminApi.batchUploadAttachmentsApi.mockResolvedValue({ items: [] });
  mockAdminApi.getAttachmentListApi.mockResolvedValue({
    items: [],
    total: 0,
  });
  mockAdminApi.getUploadRulesApi.mockResolvedValue({});
  mockAdminApi.smartUploadFile.mockResolvedValue({
    attachment: { id: 1 },
  });

  mockTenantApi.batchUploadAttachmentsApi.mockResolvedValue({ items: [] });
  mockTenantApi.getAttachmentListApi.mockResolvedValue({
    items: [],
    total: 0,
  });
  mockTenantApi.getUploadRulesApi.mockResolvedValue({});
  mockTenantApi.smartUploadFile.mockResolvedValue({
    attachment: { id: 1 },
  });
});

afterEach(() => {
  vi.useRealTimers();
});

describe('use-file-picker-core upload queue', () => {
  it('keeps avatar uploads scoped to their business type, tenant and visibility', async () => {
    const file = createFile('avatar.png', 128, 'image/png');
    const { vm, onSelect } = mountHarness({
      accept: 'image/*',
      businessType: 'avatar',
      imageOnly: true,
      multiple: false,
      selectionVisibility: 'public',
      tenantId: 0,
      visibility: 'public',
    });
    await vm.loadFiles();
    expect(mockAdminApi.getAttachmentListApi).toHaveBeenCalledWith(
      expect.objectContaining({
        'filter[tenant_id][eq]': 0,
        'filter[visibility][eq]': 'public',
      }),
    );
    vm.handleFileClick({
      id: 4,
      tenantId: 0,
      name: 'private.png',
      size: 1,
      mimeType: 'image/png',
      visibility: 'private',
    } as AttachmentInfo);
    vm.handleFileClick({
      id: 5,
      tenantId: 2,
      name: 'other.png',
      size: 1,
      mimeType: 'image/png',
      visibility: 'public',
    } as AttachmentInfo);
    expect(onSelect).not.toHaveBeenCalled();
    vm.handleCustomUpload({ file });
    expect(mockAdminApi.smartUploadFile).toHaveBeenCalledWith(
      expect.objectContaining({
        file,
        business_type: 'avatar',
        tenant_id: 0,
        visibility: 'public',
      }),
      expect.any(Function),
      expect.any(Object),
    );
  });
  it('does not call attachment APIs in local-only mode', async () => {
    const { vm } = mountHarness({ localOnly: true });
    modalLifecycle.onOpenChange?.(true);
    await vm.loadFiles();
    await vm.loadUploadRules();
    vm.handleCustomUpload({ file: createFile('private.zip', 128) });
    vm.onModalDrop(createDropEvent([createFile('private.zip', 128)]));
    await flushPromises();
    expect(mockAdminApi.getAttachmentListApi).not.toHaveBeenCalled();
    expect(mockAdminApi.getUploadRulesApi).not.toHaveBeenCalled();
    expect(mockAdminApi.smartUploadFile).not.toHaveBeenCalled();
    expect(mockAdminApi.batchUploadAttachmentsApi).not.toHaveBeenCalled();
  });
  it('blocks uploads until rules load and selects a public-only bucket automatically', async () => {
    mockTenantApi.getUploadRulesApi.mockResolvedValue({
      supported_visibilities: ['public'],
    });
    const { vm } = mountHarness({
      endpoint: 'tenant',
      uploadVisibilityOptions: true,
      visibility: 'public',
    });
    const file = createFile('logo.png', 128, 'image/png');
    const onSuccess = vi.fn();

    modalLifecycle.onOpenChange?.(true);
    vm.handleCustomUpload({ file, onSuccess });
    await flushPromises();
    expect(vm.supportedUploadVisibilities).toEqual(['public']);
    expect(vm.effectiveUploadVisibility).toBe('public');
    expect(vm.uploadTasks).toEqual([]);
    expect(onSuccess).not.toHaveBeenCalled();
    expect(mockTenantApi.smartUploadFile).not.toHaveBeenCalled();

    vm.handleCustomUpload({ file, onSuccess });
    await flushPromises();
    expect(mockTenantApi.smartUploadFile).toHaveBeenCalledOnce();
    expect(mockTenantApi.smartUploadFile).toHaveBeenCalledWith(
      { file, visibility: 'public' },
      expect.any(Function),
      { signal: expect.any(AbortSignal) },
    );
    expect(vm.uploadTasks[0]?.visibility).toBe('public');
    expect(vm.selectedIds.has(1)).toBe(true);

    modalLifecycle.onOpenChange?.(false);
    modalLifecycle.onOpenChange?.(true);
    await flushPromises();
    expect(vm.effectiveUploadVisibility).toBe('public');
    expect(mockTenantApi.getUploadRulesApi).toHaveBeenCalledTimes(2);
  });

  it('defaults to private storage and blocks uploads if the next rules read fails', async () => {
    mockTenantApi.getUploadRulesApi
      .mockResolvedValueOnce({ supported_visibilities: ['private'] })
      .mockRejectedValueOnce(new Error('Storage unavailable'))
      .mockResolvedValueOnce({ supported_visibilities: ['public'] });
    const { vm } = mountHarness({
      endpoint: 'tenant',
      uploadVisibilityOptions: true,
    });
    const file = createFile('contract.pdf', 128, 'application/pdf');

    modalLifecycle.onOpenChange?.(true);
    await flushPromises();
    expect(vm.effectiveUploadVisibility).toBe('private');
    vm.handleCustomUpload({ file });
    await flushPromises();
    expect(mockTenantApi.smartUploadFile).toHaveBeenCalledWith(
      { file, visibility: 'private' },
      expect.any(Function),
      { signal: expect.any(AbortSignal) },
    );

    modalLifecycle.onOpenChange?.(false);
    modalLifecycle.onOpenChange?.(true);
    await flushPromises();
    vm.onModalDrop(createDropEvent([file, file]));
    vm.handleCustomUpload({ file });
    expect(vm.uploadTasks.filter((task) => task.status !== 'success')).toEqual(
      [],
    );
    expect(vm.uploadRulesLoading).toBe(false);
    expect(mockTenantApi.smartUploadFile).toHaveBeenCalledOnce();
    expect(mockTenantApi.batchUploadAttachmentsApi).not.toHaveBeenCalled();

    await vm.loadUploadRules();
    expect(vm.supportedUploadVisibilities).toEqual(['public']);
    expect(vm.effectiveUploadVisibility).toBe('public');
  });

  it('retries a failed batch item with its original visibility after selecting another', async () => {
    mockTenantApi.getUploadRulesApi.mockResolvedValue({
      supported_visibilities: ['private', 'public'],
    });
    let finishBatch!: (result: {
      items: Array<{
        attachment?: { id: number };
        error?: string;
        success: boolean;
      }>;
    }) => void;
    mockTenantApi.batchUploadAttachmentsApi.mockReturnValue(
      new Promise((resolve) => {
        finishBatch = resolve;
      }),
    );
    const { vm } = mountHarness({
      endpoint: 'tenant',
      uploadVisibilityOptions: true,
    });
    const logo = createFile('logo.png', 128, 'image/png');
    const optionalImage = createFile('optional.png', 128, 'image/png');

    modalLifecycle.onOpenChange?.(true);
    await flushPromises();
    vm.selectedUploadVisibility = 'public';
    vm.onModalDrop(createDropEvent([logo, optionalImage]));
    expect(mockTenantApi.batchUploadAttachmentsApi).toHaveBeenCalledWith({
      files: [logo, optionalImage],
      visibility: 'public',
    });
    const [logoTask, optionalTask] = vm.uploadTasks;
    if (!logoTask || !optionalTask)
      throw new Error('Expected both batch tasks');
    vm.cancelTask(optionalTask);
    vm.selectedUploadVisibility = 'private';
    finishBatch({
      items: [
        { error: 'Fixture failure', success: false },
        { attachment: { id: 12 }, success: true },
      ],
    });
    await flushPromises();

    expect(logoTask).toMatchObject({ status: 'error', visibility: 'public' });
    expect(optionalTask).toMatchObject({
      status: 'cancelled',
      visibility: 'public',
    });
    expect(vm.selectedFiles).toEqual([]);
    expect(vm.effectiveUploadVisibility).toBe('private');

    vm.retryTask(logoTask);
    await flushPromises();
    expect(mockTenantApi.smartUploadFile).toHaveBeenCalledOnce();
    expect(mockTenantApi.smartUploadFile).toHaveBeenCalledWith(
      { file: logo, visibility: 'public' },
      expect.any(Function),
      { signal: expect.any(AbortSignal) },
    );
  });

  it('ignores rules from an earlier modal session that finishes after the current read', async () => {
    let resolveEarlier:
      | ((value: { supported_visibilities: string[] }) => void)
      | undefined;
    mockTenantApi.getUploadRulesApi
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveEarlier = resolve;
          }),
      )
      .mockResolvedValueOnce({ supported_visibilities: ['public'] });
    const { vm } = mountHarness({
      endpoint: 'tenant',
      uploadVisibilityOptions: true,
    });
    modalLifecycle.onOpenChange?.(true);
    modalLifecycle.onOpenChange?.(false);
    modalLifecycle.onOpenChange?.(true);
    await flushPromises();
    expect(vm.supportedUploadVisibilities).toEqual(['public']);
    expect(vm.effectiveUploadVisibility).toBe('public');

    if (!resolveEarlier) throw new Error('Expected the earlier rules read');
    resolveEarlier({ supported_visibilities: ['private'] });
    await flushPromises();
    expect(vm.supportedUploadVisibilities).toEqual(['public']);
    expect(vm.effectiveUploadVisibility).toBe('public');
  });

  it('retains a public-only bucket across multi-file selections', async () => {
    mockTenantApi.getUploadRulesApi.mockResolvedValue({
      supported_visibilities: ['public'],
    });
    const { vm } = mountHarness({
      endpoint: 'tenant',
      uploadVisibilityOptions: true,
    });
    modalLifecycle.onOpenChange?.(true);
    await flushPromises();
    vm.selectedUploadVisibility = 'public';
    const first = createFile('first.bin', FILE_PICKER_BATCH_SIZE_THRESHOLD + 1);
    const second = createFile(
      'second.bin',
      FILE_PICKER_BATCH_SIZE_THRESHOLD + 2,
    );
    vm.snapshotUploadSelection(first, [first, second]);
    vm.handleCustomUpload({ file: first });
    vm.snapshotUploadSelection(second, [first, second]);
    vm.handleCustomUpload({ file: second });
    await flushPromises();
    expect(mockTenantApi.smartUploadFile).toHaveBeenCalledTimes(2);
    expect(
      mockTenantApi.smartUploadFile.mock.calls.map(
        ([payload]) => payload.visibility,
      ),
    ).toEqual(['public', 'public']);
    expect(vm.effectiveUploadVisibility).toBe('public');
  });

  it('shows the storage configuration error without automatically retrying it', async () => {
    const explanation = 'Public attachments require a public Qiniu bucket.';
    mockAdminApi.smartUploadFile.mockRejectedValueOnce(
      Object.assign(new Error('Request failed with status code 422'), {
        response: {
          data: { code: 5002, message: explanation },
          status: 422,
        },
      }),
    );
    const { vm } = mountHarness({ maxRetries: 2, visibility: 'public' });

    vm.handleCustomUpload({
      file: createFile('logo.png', FILE_PICKER_BATCH_SIZE_THRESHOLD + 1),
    });
    await flushPromises();

    expect(mockAdminApi.smartUploadFile).toHaveBeenCalledTimes(1);
    expect(vm.uploadTasks[0]).toMatchObject({
      error: explanation,
      retryCount: 0,
      status: 'error',
    });
  });

  it('creates queued tasks when handling custom uploads', async () => {
    let resolveUpload:
      | ((value: { attachment?: { id: number } }) => void)
      | undefined;
    const uploadPromise = new Promise<{ attachment?: { id: number } }>(
      (resolve) => {
        resolveUpload = resolve;
      },
    );
    mockAdminApi.smartUploadFile.mockReturnValue(uploadPromise);

    const { vm } = mountHarness();
    const file = createFile('large.bin', FILE_PICKER_BATCH_SIZE_THRESHOLD + 1);
    const onSuccess = vi.fn();

    vm.handleCustomUpload({ file, onSuccess });
    await flushPromises();

    expect(onSuccess).toHaveBeenCalled();
    expect(mockAdminApi.smartUploadFile).toHaveBeenCalledTimes(1);
    expect(vm.uploading).toBe(true);
    expect(vm.uploadTasks).toHaveLength(1);
    expect(vm.uploadTasks[0]?.name).toBe('large.bin');
    expect(vm.uploadTasks[0]?.status).toBe('uploading');

    if (!resolveUpload) {
      throw new Error('Expected upload resolver to be initialized');
    }
    resolveUpload({ attachment: { id: 10 } });
    await flushPromises();
  });

  it('batches small files and queues large files during drop uploads', async () => {
    let resolveUpload:
      | ((value: { attachment?: { id: number } }) => void)
      | undefined;
    const uploadPromise = new Promise<{ attachment?: { id: number } }>(
      (resolve) => {
        resolveUpload = resolve;
      },
    );
    mockAdminApi.smartUploadFile.mockReturnValue(uploadPromise);
    mockAdminApi.batchUploadAttachmentsApi.mockResolvedValue({
      items: [
        { success: true, attachment: { id: 101 } },
        { success: true, attachment: { id: 102 } },
      ],
    });

    const { vm } = mountHarness();
    const smallA = createFile(
      'small-a.png',
      FILE_PICKER_BATCH_SIZE_THRESHOLD - 1,
      'image/png',
    );
    const smallB = createFile(
      'small-b.png',
      FILE_PICKER_BATCH_SIZE_THRESHOLD - 2,
      'image/png',
    );
    const large = createFile(
      'large.zip',
      FILE_PICKER_BATCH_SIZE_THRESHOLD + 4,
      'application/zip',
    );

    vm.onModalDrop(createDropEvent([smallA, smallB, large]));
    await flushPromises();

    expect(mockAdminApi.batchUploadAttachmentsApi).toHaveBeenCalledWith({
      files: [smallA, smallB],
      visibility: 'private',
      tenant_id: 0,
    });
    expect(mockAdminApi.smartUploadFile).toHaveBeenCalledTimes(1);

    const taskNames = vm.uploadTasks.map((task) => task.name);
    expect(taskNames).toEqual(['small-a.png', 'small-b.png', 'large.zip']);
    expect(
      vm.uploadTasks.find((task) => task.name === 'large.zip')?.status,
    ).toBe('uploading');
    expect(
      vm.uploadTasks.filter((task) => task.name.startsWith('small-')),
    ).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ status: 'success' }),
        expect.objectContaining({ status: 'success' }),
      ]),
    );

    if (!resolveUpload) {
      throw new Error('Expected upload resolver to be initialized');
    }
    resolveUpload({ attachment: { id: 200 } });
    await flushPromises();
    expect(vm.selectedFiles.map((file) => file.id)).toEqual([101, 102, 200]);
  });

  it('keeps selected attachments in input order when uploads finish out of order', async () => {
    const resolvers = new Map<
      string,
      (value: { attachment: { id: number; name: string } }) => void
    >();
    mockAdminApi.smartUploadFile.mockImplementation(
      ({ file }: { file: File }) =>
        new Promise((resolve) => {
          resolvers.set(file.name, resolve);
        }),
    );
    const { vm } = mountHarness({ maxConcurrency: 3 });
    const files = ['A.bin', 'B.bin', 'C.bin'].map((name) =>
      createFile(name, FILE_PICKER_BATCH_SIZE_THRESHOLD + 1),
    );

    for (const file of files) vm.handleCustomUpload({ file });
    await flushPromises();

    resolvers.get('B.bin')?.({ attachment: { id: 2, name: 'B.bin' } });
    resolvers.get('C.bin')?.({ attachment: { id: 3, name: 'C.bin' } });
    await flushPromises();
    expect(vm.selectedFiles.map((file) => file.id)).toEqual([2, 3]);

    resolvers.get('A.bin')?.({ attachment: { id: 1, name: 'A.bin' } });
    await flushPromises();
    expect(vm.selectedFiles.map((file) => file.id)).toEqual([1, 2, 3]);
    expect(vm.selectedFiles.map((file) => file.name)).toEqual([
      'A.bin',
      'B.bin',
      'C.bin',
    ]);
    expect(vm.uploadTasks.map((task) => task.name)).toEqual([
      'A.bin',
      'B.bin',
      'C.bin',
    ]);
  });

  function delayedUpload() {
    let finish!: (id: number) => void;
    mockAdminApi.smartUploadFile.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = (id) => resolve({ attachment: { id } });
      }),
    );
    return finish;
  }

  it('resolves duplicate ids to their first position and confirms only a finished batch', async () => {
    const finishA = delayedUpload();
    const finishB = delayedUpload();
    const finishC = delayedUpload();
    const { vm, onSelect } = mountHarness({ maxConcurrency: 3 });
    for (const name of ['A', 'B', 'C'])
      vm.handleCustomUpload({ file: createFile(name, 128) });
    finishC(1);
    finishB(2);
    await flushPromises();
    vm.handleConfirm();
    expect(onSelect).not.toHaveBeenCalled();
    finishA(1);
    await flushPromises();
    vm.handleConfirm();
    expect(onSelect).toHaveBeenCalledWith([
      expect.objectContaining({ id: 1 }),
      expect.objectContaining({ id: 2 }),
    ]);
  });

  it('respects deselection even if an earlier duplicate succeeds later', async () => {
    const finish = delayedUpload();
    const { vm } = mountHarness();
    vm.handleCustomUpload({ file: createFile('old', 128) });
    vm.handleCustomUpload({ file: createFile('new', 128) });
    await flushPromises();
    const selected = vm.selectedFiles[0];
    if (!selected) throw new Error('Missing selected upload');
    vm.handleFileClick(selected);
    finish(selected.id);
    await flushPromises();
    expect(vm.selectedFiles).toEqual([]);
  });

  it('keeps later uploads alive when the previous batch cleanup expires', async () => {
    vi.useFakeTimers();
    const { vm } = mountHarness();
    vm.handleCustomUpload({ file: createFile('first', 128) });
    await flushPromises();
    const finish = delayedUpload();
    vm.handleCustomUpload({ file: createFile('second', 128) });
    await vi.advanceTimersByTimeAsync(650);
    expect(
      vm.uploadTasks.some(
        (t) => t.name === 'second' && t.status === 'uploading',
      ),
    ).toBe(true);
    finish(2);
    await flushPromises();
    await vi.advanceTimersByTimeAsync(600);
    expect(vm.uploadTasks).toEqual([]);
  });

  it('does not start a delayed retry twice when its neighbour finishes', async () => {
    vi.useFakeTimers();
    mockAdminApi.smartUploadFile.mockRejectedValueOnce(new Error('busy'));
    const finish = delayedUpload();
    const { vm } = mountHarness({ maxRetries: 1 });
    for (const name of ['A', 'B'])
      vm.handleCustomUpload({ file: createFile(name, 128) });
    await flushPromises();
    finish(2);
    await flushPromises();
    expect(mockAdminApi.smartUploadFile).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1000);
    expect(mockAdminApi.smartUploadFile).toHaveBeenCalledTimes(3);
    expect(vm.uploadTasks.map((t) => t.status)).toEqual(['success', 'success']);
  });

  it('ignores a cancelled attempt when its retry is running', async () => {
    const old = delayedUpload();
    const current = delayedUpload();
    const { vm } = mountHarness();
    vm.handleCustomUpload({ file: createFile('A', 128) });
    const task = vm.uploadTasks[0];
    if (!task) throw new Error('Missing active upload');
    vm.cancelTask(task);
    vm.retryTask(task);
    old(1);
    await flushPromises();
    expect(vm.selectedFiles).toEqual([]);
    current(2);
    await flushPromises();
    expect([...vm.selectedIds]).toEqual([2]);
  });

  it('retains the input position across size partitions and repeated files', async () => {
    const small = createFile('small', 128);
    const large = createFile('large', FILE_PICKER_BATCH_SIZE_THRESHOLD + 1);
    const finish = delayedUpload();
    mockAdminApi.batchUploadAttachmentsApi.mockResolvedValueOnce({
      items: [
        { success: true, attachment: { id: 1 } },
        { success: true, attachment: { id: 1 } },
      ],
    });
    const { vm } = mountHarness({ maxConcurrency: 4 });
    vm.onModalDrop(createDropEvent([small, large, small]));
    finish(2);
    await flushPromises();
    expect(vm.uploadTasks.map((t) => t.name)).toEqual([
      'small',
      'large',
      'small',
    ]);
    expect([...vm.selectedIds]).toEqual([1, 2]);
  });

  it('ignores an upload that finishes after the picker session is reopened', async () => {
    let resolveUpload!: (value: { attachment: { id: number } }) => void;
    mockAdminApi.smartUploadFile.mockReturnValue(
      new Promise((resolve) => {
        resolveUpload = resolve;
      }),
    );
    const { vm } = mountHarness({ maxConcurrency: 1 });
    vm.handleCustomUpload({
      file: createFile('old.bin', FILE_PICKER_BATCH_SIZE_THRESHOLD + 1),
    });
    await flushPromises();

    modalLifecycle.onOpenChange?.(true);
    resolveUpload({ attachment: { id: 99 } });
    await flushPromises();

    expect(vm.selectedFiles).toEqual([]);
    expect(vm.selectedIds.size).toBe(0);
    expect(vm.uploadTasks).toEqual([]);
  });

  it('selects uploaded ids and refreshes the list after success', async () => {
    vi.useFakeTimers();
    mockAdminApi.smartUploadFile.mockResolvedValue({
      attachment: { id: 55 },
    });

    const { vm } = mountHarness();
    const file = createFile(
      'avatar.png',
      FILE_PICKER_BATCH_SIZE_THRESHOLD + 2,
      'image/png',
    );

    vm.handleCustomUpload({ file });
    await flushPromises();
    await vi.advanceTimersByTimeAsync(600);
    await flushPromises();

    expect(vm.selectedIds.has(55)).toBe(true);
    expect(mockAdminApi.getAttachmentListApi).toHaveBeenCalledTimes(1);
  });

  it('clears completed and error tasks from the queue', () => {
    const { vm } = mountHarness();
    vm.uploadTasks = [
      createTask('success.log', 'success'),
      createTask('pending.log', 'pending'),
      createTask('error.log', 'error'),
      createTask('uploading.log', 'uploading'),
      createTask('cancelled.log', 'cancelled'),
    ];

    vm.clearCompletedTasks();
    expect(vm.uploadTasks.map((task) => task.status)).toEqual(
      expect.arrayContaining(['pending', 'error', 'uploading']),
    );
    expect(vm.uploadTasks.some((task) => task.status === 'success')).toBe(
      false,
    );
    expect(vm.uploadTasks.some((task) => task.status === 'cancelled')).toBe(
      false,
    );

    vm.clearErrors();
    expect(vm.uploadTasks.some((task) => task.status === 'error')).toBe(false);
  });

  it('retries all error tasks and restarts uploads', async () => {
    let resolveUpload:
      | ((value: { attachment?: { id: number } }) => void)
      | undefined;
    const uploadPromise = new Promise<{ attachment?: { id: number } }>(
      (resolve) => {
        resolveUpload = resolve;
      },
    );
    mockAdminApi.smartUploadFile.mockReturnValue(uploadPromise);

    const { vm } = mountHarness({ maxConcurrency: 5 });
    vm.uploadTasks = [
      createTask('error-a.log', 'error'),
      createTask('error-b.log', 'error'),
    ];

    vm.retryAllErrors();
    await flushPromises();

    expect(mockAdminApi.smartUploadFile).toHaveBeenCalledTimes(2);
    expect(vm.uploadTasks.every((task) => task.status === 'uploading')).toBe(
      true,
    );

    if (!resolveUpload) {
      throw new Error('Expected upload resolver to be initialized');
    }
    resolveUpload({ attachment: { id: 301 } });
  });
});
