import type {
  AttachmentListQueryParams,
  FilePickerProps,
  UploadRules,
  UploadTask,
} from './types';

import type { AttachmentInfo, StorageVisibility } from '#/types/attachment';

import {
  computed,
  markRaw,
  nextTick,
  onBeforeUnmount,
  reactive,
  ref,
  watch,
} from 'vue';
import { useRoute } from 'vue-router';

import { useVbenModal } from '@vben/common-ui';

import { message } from 'ant-design-vue';

import {
  batchUploadAttachmentsApi as adminBatchUploadApi,
  getAttachmentListApi as adminGetAttachmentListApi,
  getUploadRulesApi as adminGetUploadRulesApi,
  smartUploadFile as adminSmartUploadFile,
} from '#/api/admin/attachment';
import { transformAttachmentInfo } from '#/api/shared/attachment-transform';
import {
  batchUploadAttachmentsApi as tenantBatchUploadApi,
  getAttachmentListApi as tenantGetAttachmentListApi,
  getUploadRulesApi as tenantGetUploadRulesApi,
  smartUploadFile as tenantSmartUploadFile,
} from '#/api/tenant/attachment';
import { $t } from '#/locales';
import { getErrorMessage, getErrorStatus } from '#/utils/error-helpers';
import { formatFileSize } from '#/utils/file';
import { getAttachmentUrl } from '#/utils/image';

import {
  buildFilePickerListQuery,
  buildFilePickerUploadPlan,
  normalizeUploadRulesResponse,
  resolveAcceptMimeFilter,
  resolveFilePickerEndpoint,
  validateFilePickerFile,
} from './file-picker-contracts';
import { acceptsFileType } from './local-file-selection';

interface UseFilePickerCoreOptions {
  onSelect: (files: AttachmentInfo[]) => void;
  props: Pick<
    FilePickerProps,
    | 'businessType'
    | 'endpoint'
    | 'localOnly'
    | 'selectionVisibility'
    | 'tenantId'
  > &
    Required<
      Omit<
        FilePickerProps,
        | 'businessType'
        | 'endpoint'
        | 'localOnly'
        | 'selectionVisibility'
        | 'tenantId'
      >
    >;
}

interface UploadRequestPayload {
  file: File;
  onSuccess?: (body?: unknown) => void;
}

type UploadProgress = { percent: number };
type UploadSignalOptions = { signal: AbortSignal };

function isUploadRequestPayload(value: unknown): value is UploadRequestPayload {
  return (
    typeof value === 'object' &&
    value !== null &&
    'file' in value &&
    (value as { file: unknown }).file instanceof File
  );
}

export function useFilePickerCore(options: UseFilePickerCoreOptions) {
  const { onSelect, props } = options;
  const route = props.localOnly ? null : useRoute();

  const resolvedEndpoint = computed(() => {
    return resolveFilePickerEndpoint(
      props.endpoint,
      route?.path ?? window.location.pathname,
    );
  });

  const uploadRules = ref<null | UploadRules>(null);
  const uploadRulesLoading = ref(false);
  let uploadRulesRequest = 0;
  let selectionSnapshots = new WeakMap<File, StorageVisibility>();
  const supportedUploadVisibilities = computed(
    () => uploadRules.value?.supportedVisibilities ?? [],
  );
  const selectedUploadVisibility = ref<StorageVisibility>();
  const effectiveUploadVisibility = computed(() => {
    if (
      props.selectionVisibility &&
      uploadRules.value &&
      !supportedUploadVisibilities.value.includes(props.selectionVisibility)
    )
      return undefined;
    if (supportedUploadVisibilities.value.length === 1)
      return supportedUploadVisibilities.value[0];
    if (!props.uploadVisibilityOptions) return props.visibility;
    const selected = selectedUploadVisibility.value;
    return selected && supportedUploadVisibilities.value.includes(selected)
      ? selected
      : undefined;
  });
  const effectiveMaxFileSize = computed(() => {
    if (uploadRules.value) {
      return Math.min(
        props.maxFileSize,
        uploadRules.value.maxFileSizeMb * 1024 * 1024,
      );
    }
    return props.maxFileSize;
  });

  watch(
    resolvedEndpoint,
    () => {
      uploadRulesRequest += 1;
      uploadRules.value = null;
      uploadRulesLoading.value = false;
      selectedUploadVisibility.value = undefined;
      selectionSnapshots = new WeakMap<File, StorageVisibility>();
    },
    { flush: 'sync' },
  );

  async function loadUploadRules() {
    if (props.localOnly) return;
    if (!props.uploadVisibilityOptions && uploadRules.value) return;
    const request = ++uploadRulesRequest;
    uploadRulesLoading.value = true;
    if (props.uploadVisibilityOptions) {
      uploadRules.value = null;
      selectedUploadVisibility.value = undefined;
    }
    try {
      const api =
        resolvedEndpoint.value === 'admin'
          ? adminGetUploadRulesApi
          : tenantGetUploadRulesApi;
      const rules = props.uploadVisibilityOptions
        ? await api({ showCodeMessage: false, showErrorMessage: false })
        : await api();
      if (request !== uploadRulesRequest) return;
      uploadRules.value = normalizeUploadRulesResponse(rules);
      selectedUploadVisibility.value =
        supportedUploadVisibilities.value.includes('private')
          ? 'private'
          : supportedUploadVisibilities.value[0];
    } catch {
      // A failed read keeps configurable upload visibility unavailable.
    } finally {
      if (request === uploadRulesRequest) uploadRulesLoading.value = false;
    }
  }

  const [Modal, modalApi] = useVbenModal({
    onOpenChange: (isOpen) => {
      invalidateUploadSession();
      uploadRulesRequest += 1;
      selectionSnapshots = new WeakMap<File, StorageVisibility>();
      uploadRulesLoading.value = false;
      selectedUploadVisibility.value = undefined;
      if (props.uploadVisibilityOptions) uploadRules.value = null;
      if (isOpen) {
        nextSelectionOrder = 0;
        clearSelection();
      }
      if (isOpen && !props.localOnly) {
        void loadFiles();
        void loadUploadRules();
      }
    },
  });

  const loading = ref(false);
  const uploading = computed(() =>
    uploadTasks.value.some(
      (task) => task.status === 'pending' || task.status === 'uploading',
    ),
  );
  const files = ref<AttachmentInfo[]>([]);
  const selectedRecords = ref<AttachmentInfo[]>([]);
  const selectedIds = ref<Set<number>>(new Set());
  const selectedOrderById = new Map<number, number>();
  let nextSelectionOrder = 0;
  let uploadSessionId = 0;
  let listRequest = 0;
  let completionTimer: ReturnType<typeof setTimeout> | undefined;
  const removedBefore = new Map<number, number>();
  const searchKeyword = ref('');
  const categoryFilter = ref<string>('');
  const currentPage = ref(1);
  const pageSize = ref(18);
  const total = ref(0);
  const viewMode = ref<'grid' | 'list'>('grid');
  const isDragOver = ref(false);
  let dragCounter = 0;
  const uploadTasks = ref<UploadTask[]>([]);
  const previewVisible = ref(false);
  const previewUrl = ref('');

  function clearSelection() {
    selectedIds.value = new Set();
    selectedRecords.value = [];
    selectedOrderById.clear();
    removedBefore.clear();
  }

  function appendSelectedRecord(
    record: AttachmentInfo,
    selectionOrder = nextSelectionOrder++,
  ) {
    if (!record.id || selectionOrder < (removedBefore.get(record.id) ?? 0))
      return;
    const previous = selectedOrderById.get(record.id);
    if (props.multiple) {
      if (previous !== undefined && previous <= selectionOrder) return;
    } else {
      if (
        [...selectedOrderById.values()].some((order) => order > selectionOrder)
      )
        return;
      clearSelection();
    }
    selectedOrderById.set(record.id, selectionOrder);
    const records = [
      ...selectedRecords.value.filter((item) => item.id !== record.id),
      record,
    ].toSorted(
      (left, right) =>
        (selectedOrderById.get(left.id) ?? Number.MAX_SAFE_INTEGER) -
        (selectedOrderById.get(right.id) ?? Number.MAX_SAFE_INTEGER),
    );
    const retainedRecords = records.slice(0, props.maxCount);
    const retainedIds = new Set(retainedRecords.map((item) => item.id));
    for (const id of selectedOrderById.keys()) {
      if (!retainedIds.has(id)) selectedOrderById.delete(id);
    }
    selectedRecords.value = retainedRecords;
    selectedIds.value = retainedIds;
  }

  function invalidateUploadSession() {
    uploadSessionId += 1;
    listRequest += 1;
    loading.value = false;
    clearTimeout(completionTimer);
    for (const task of uploadTasks.value) {
      if (task.status === 'uploading' && task.abortController) {
        task.abortController.abort();
      }
      task.status = 'cancelled';
      task.abortController = undefined;
    }
    uploadTasks.value = [];
  }

  const uploadingCount = computed(
    () =>
      uploadTasks.value.filter((task) => task.status === 'uploading').length,
  );
  const errorCount = computed(
    () => uploadTasks.value.filter((task) => task.status === 'error').length,
  );

  const acceptMimeFilter = computed(() =>
    resolveAcceptMimeFilter(props.accept),
  );

  const showCategoryFilter = computed(
    () => !props.imageOnly && !acceptMimeFilter.value,
  );

  const categoryOptions = computed(() => [
    { label: $t('shared.filePicker.allCategories'), value: '' },
    { label: $t('shared.filePicker.categories.image'), value: 'image' },
    { label: $t('shared.filePicker.categories.document'), value: 'document' },
    { label: $t('shared.filePicker.categories.video'), value: 'video' },
    { label: $t('shared.filePicker.categories.audio'), value: 'audio' },
    { label: $t('shared.filePicker.categories.archive'), value: 'archive' },
    { label: $t('shared.filePicker.categories.other'), value: 'other' },
  ]);

  const selectedFiles = computed(() => {
    const available = new Map(
      [...files.value, ...selectedRecords.value].map((file) => [file.id, file]),
    );
    const selected: AttachmentInfo[] = [];
    for (const id of selectedIds.value) {
      const file = available.get(id);
      if (file) selected.push(file);
    }
    return selected;
  });

  function isImage(file: AttachmentInfo): boolean {
    return file.category === 'image' || !!file.mimeType?.startsWith('image/');
  }

  function getPreviewUrl(file: AttachmentInfo): null | string {
    if (!isImage(file)) return null;
    return getAttachmentUrl(file, {
      preset: 'thumb',
      format: 'webp',
      quality: 75,
    });
  }

  function getFullPreviewUrl(file: AttachmentInfo): null | string {
    if (!isImage(file)) return null;
    return getAttachmentUrl(file);
  }

  function openPreview(file: AttachmentInfo) {
    const url = getFullPreviewUrl(file);
    if (!url) return;
    previewUrl.value = url;
    previewVisible.value = true;
  }

  async function loadFiles() {
    if (props.localOnly) return;
    const request = ++listRequest;
    loading.value = true;
    try {
      const params: AttachmentListQueryParams = buildFilePickerListQuery({
        acceptMimeFilter: acceptMimeFilter.value,
        categoryFilter: categoryFilter.value,
        currentPage: currentPage.value,
        imageOnly: props.imageOnly,
        pageSize: pageSize.value,
        searchKeyword: searchKeyword.value,
      });
      if (props.tenantId !== undefined && resolvedEndpoint.value === 'admin') {
        params['filter[tenant_id][eq]'] = props.tenantId;
      }
      if (props.selectionVisibility) {
        params['filter[visibility][eq]'] = props.selectionVisibility;
      }
      const listApi =
        resolvedEndpoint.value === 'admin'
          ? adminGetAttachmentListApi
          : tenantGetAttachmentListApi;
      const result = await listApi(params);
      if (request !== listRequest) return;
      files.value = result.items;
      total.value = result.total;
    } catch {
      //
    } finally {
      if (request === listRequest) loading.value = false;
    }
  }

  function handleSearch() {
    currentPage.value = 1;
    void loadFiles();
  }

  function handleCategoryChange() {
    currentPage.value = 1;
    void loadFiles();
  }

  function handlePageChange(page: number) {
    currentPage.value = page;
    void loadFiles();
  }

  function canSelect(file: AttachmentInfo) {
    if (
      props.selectionVisibility &&
      file.visibility !== props.selectionVisibility
    )
      return false;
    if (
      props.tenantId !== undefined &&
      resolvedEndpoint.value === 'admin' &&
      file.tenantId !== props.tenantId
    )
      return false;
    if (file.size > props.maxFileSize) {
      message.warning(
        $t('shared.filePicker.fileTooLarge', {
          maxSize: formatFileSize(props.maxFileSize),
        }),
      );
      return false;
    }
    if (
      (props.imageOnly && !file.mimeType?.startsWith('image/')) ||
      !acceptsFileType(file.name, file.mimeType ?? '', props.accept)
    ) {
      message.warning($t('shared.filePicker.localTypeRejected'));
      return false;
    }
    return true;
  }

  function handleFileClick(file: AttachmentInfo) {
    if (props.localOnly || !canSelect(file)) return;
    if (props.multiple) {
      if (selectedIds.value.has(file.id)) {
        selectedIds.value.delete(file.id);
        selectedRecords.value = selectedRecords.value.filter(
          (item) => item.id !== file.id,
        );
        selectedOrderById.delete(file.id);
        removedBefore.set(file.id, nextSelectionOrder);
      } else if (selectedIds.value.size < props.maxCount) {
        appendSelectedRecord(file);
      } else {
        message.warning(
          $t('shared.filePicker.maxCountExceeded', { count: props.maxCount }),
        );
      }
      selectedIds.value = new Set(selectedIds.value);
      return;
    }
    onSelect([file]);
    modalApi.close();
  }

  function validateFile(file: File): null | string {
    if (!acceptsFileType(file.name, file.type, props.accept)) {
      return $t('shared.filePicker.localTypeRejected');
    }
    return validateFilePickerFile({
      effectiveMaxFileSize: effectiveMaxFileSize.value,
      file,
      imageOnly: props.imageOnly,
      translate: $t,
      uploadRules: uploadRules.value,
    });
  }

  function createPendingUploadTask(
    file: File,
    visibility: StorageVisibility,
  ): UploadTask {
    return {
      uid: `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`,
      file,
      name: file.name,
      size: file.size,
      visibility,
      selectionOrder: nextSelectionOrder++,
      sessionId: uploadSessionId,
      status: 'pending',
      percent: 0,
      retryCount: 0,
    };
  }

  async function executeUploadTask(task: UploadTask): Promise<void> {
    const taskSessionId = task.sessionId ?? uploadSessionId;
    task.sessionId = taskSessionId;
    task.status = 'uploading';
    task.percent = 0;
    const controller = markRaw(new AbortController());
    task.abortController = controller;
    const current = () =>
      taskSessionId === uploadSessionId &&
      task.abortController === controller &&
      !controller.signal.aborted;
    try {
      const uploadFn =
        resolvedEndpoint.value === 'admin'
          ? (
              payload: { file: File; visibility: StorageVisibility },
              onProgress: (progress: UploadProgress) => void,
              requestOptions: UploadSignalOptions,
            ) =>
              adminSmartUploadFile(
                {
                  business_type: props.businessType,
                  file: payload.file,
                  tenant_id: props.tenantId ?? 0,
                  visibility: payload.visibility,
                },
                onProgress,
                requestOptions,
              )
          : (
              payload: { file: File; visibility: StorageVisibility },
              onProgress: (progress: UploadProgress) => void,
              requestOptions: UploadSignalOptions,
            ) =>
              tenantSmartUploadFile(
                { ...payload, business_type: props.businessType },
                onProgress,
                requestOptions,
              );
      const result = await uploadFn(
        { file: task.file, visibility: task.visibility },
        (progress) => {
          if (current()) task.percent = progress.percent;
        },
        { signal: controller.signal },
      );
      if (!current()) return;
      if (!result.attachment?.id) {
        task.status = 'error';
        task.error = $t('shared.filePicker.uploadFailed');
        return;
      }
      task.status = 'success';
      task.percent = 100;

      appendSelectedRecord(
        transformAttachmentInfo(result.attachment),
        task.selectionOrder,
      );
    } catch (error: unknown) {
      if (!current()) return;
      if ((error as Error)?.name === 'AbortError') {
        task.status = 'cancelled';
        return;
      }
      if (getErrorStatus(error) !== 422 && task.retryCount < props.maxRetries) {
        task.retryCount += 1;
        // Keep this slot occupied until the retry starts.
        await new Promise((resolve) => {
          setTimeout(resolve, 1000 * task.retryCount);
        });
        if (!current()) {
          return;
        }
        return executeUploadTask(task);
      }
      task.status = 'error';
      task.error = getErrorMessage(error, 'shared.filePicker.uploadFailed');
    } finally {
      if (task.abortController === controller) task.abortController = undefined;
      await nextTick();
      if (taskSessionId === uploadSessionId) checkAllUploadsComplete();
    }
  }

  function checkAllUploadsComplete() {
    if (
      uploading.value ||
      uploadTasks.value.some((task) => task.status === 'error')
    )
      return;
    clearTimeout(completionTimer);
    completionTimer = setTimeout(() => {
      uploadTasks.value = [];
      void loadFiles();
    }, 600);
  }

  function processQueue() {
    const activeCount = uploadTasks.value.filter(
      (task) => task.status === 'uploading',
    ).length;
    const pendingTasks = uploadTasks.value.filter(
      (task) => task.status === 'pending',
    );
    if (activeCount >= props.maxConcurrency || pendingTasks.length === 0)
      return;
    for (const task of pendingTasks.slice(
      0,
      props.maxConcurrency - activeCount,
    )) {
      void executeUploadTask(task).finally(() => processQueue());
    }
  }

  async function executeBatchUpload(
    batchTasks: UploadTask[],
    visibility: StorageVisibility,
  ): Promise<void> {
    const batchSessionId = uploadSessionId;
    const batchFiles = batchTasks.map((task) => task.file);
    for (const task of batchTasks) {
      task.status = 'uploading';
      task.percent = 50;
    }
    // A cancelled batch item can already have a separate single-file retry.
    const active = (task: UploadTask) =>
      task.status === 'uploading' && !task.abortController;
    try {
      const batchApi =
        resolvedEndpoint.value === 'admin'
          ? (payload: {
              business_type?: string;
              files: File[];
              visibility?: 'private' | 'public';
            }) =>
              adminBatchUploadApi({
                ...payload,
                tenant_id: props.tenantId ?? 0,
              })
          : tenantBatchUploadApi;

      const result = await batchApi({
        business_type: props.businessType,
        files: batchFiles,
        visibility,
      });
      if (batchSessionId !== uploadSessionId) return;
      for (const [i, task] of batchTasks.entries()) {
        const item = result.items[i];
        if (!task || !active(task)) continue;
        if (item?.success && item.attachment?.id) {
          task.status = 'success';
          task.percent = 100;
          appendSelectedRecord(
            transformAttachmentInfo(item.attachment),
            task.selectionOrder,
          );
          continue;
        }
        task.status = 'error';
        task.error = item?.error ?? $t('shared.filePicker.uploadFailed');
      }
    } catch (error: unknown) {
      if (batchSessionId !== uploadSessionId) return;
      const messageText =
        (error as Error).message ?? $t('shared.filePicker.uploadFailed');
      for (const task of batchTasks) {
        if (active(task)) {
          task.status = 'error';
          task.error = messageText;
        }
      }
    } finally {
      await nextTick();
      if (batchSessionId === uploadSessionId) checkAllUploadsComplete();
    }
  }

  function addFilesToQueue(
    fileList: File[],
    snapshotVisibility?: StorageVisibility,
  ) {
    if (props.localOnly) return;
    const visibility = snapshotVisibility ?? effectiveUploadVisibility.value;
    if (!visibility) return;
    if (
      props.uploadVisibilityOptions &&
      !supportedUploadVisibilities.value.includes(visibility)
    )
      return;
    const validFiles: File[] = [];
    for (const file of fileList) {
      const errorText = validateFile(file);
      if (errorText) {
        message.error(`${file.name}: ${errorText}`);
        continue;
      }
      validFiles.push(file);
    }
    if (validFiles.length === 0) return;

    clearTimeout(completionTimer);
    // Allocate one position per occurrence before splitting by file size.
    const tasks = validFiles.map((file) =>
      reactive(createPendingUploadTask(file, visibility)),
    );
    const uploadPlan = buildFilePickerUploadPlan({ files: tasks });
    uploadTasks.value.push(...tasks);
    for (const batch of uploadPlan.batchedFiles) {
      void executeBatchUpload(batch, visibility).finally(processQueue);
    }

    if (uploadTasks.value.some((task) => task.status === 'pending')) {
      processQueue();
    }
    if (
      props.uploadVisibilityOptions &&
      supportedUploadVisibilities.value.length > 1 &&
      visibility === 'public'
    ) {
      selectedUploadVisibility.value =
        supportedUploadVisibilities.value.includes('private')
          ? 'private'
          : undefined;
    }
    return true;
  }

  function snapshotUploadSelection(file: File, fileList: File[]) {
    if (!props.uploadVisibilityOptions || selectionSnapshots.has(file)) return;
    const visibility = effectiveUploadVisibility.value;
    if (!visibility) return;
    for (const item of fileList) selectionSnapshots.set(item, visibility);
  }

  function handleCustomUpload(options: unknown) {
    if (props.localOnly) return;
    if (!isUploadRequestPayload(options)) {
      return;
    }
    const payload = options;
    const visibility = selectionSnapshots.get(payload.file);
    selectionSnapshots.delete(payload.file);
    if (addFilesToQueue([payload.file], visibility)) payload.onSuccess?.();
  }

  function cancelTask(task: UploadTask) {
    if (task.status === 'uploading' && task.abortController) {
      task.abortController.abort();
    }
    task.status = 'cancelled';
    processQueue();
    checkAllUploadsComplete();
  }

  function retryTask(task: UploadTask) {
    if (task.status !== 'error' && task.status !== 'cancelled') return;
    if (
      props.uploadVisibilityOptions &&
      !supportedUploadVisibilities.value.includes(task.visibility)
    )
      return;
    clearTimeout(completionTimer);
    task.status = 'pending';
    task.percent = 0;
    task.error = undefined;
    task.retryCount = 0;
    processQueue();
  }

  function clearCompletedTasks() {
    uploadTasks.value = uploadTasks.value.filter(
      (task) =>
        task.status === 'uploading' ||
        task.status === 'pending' ||
        task.status === 'error',
    );
  }

  function clearErrors() {
    uploadTasks.value = uploadTasks.value.filter(
      (task) => task.status !== 'error',
    );
  }

  function retryAllErrors() {
    uploadTasks.value
      .filter((task) => task.status === 'error')
      .forEach((task) => retryTask(task));
  }

  function hasFiles(event: DragEvent) {
    return !!event.dataTransfer?.types?.includes('Files');
  }

  function onModalDragEnter(event: DragEvent) {
    if (!effectiveUploadVisibility.value || !hasFiles(event)) return;
    dragCounter += 1;
    isDragOver.value = true;
  }

  function onModalDragOver(event: DragEvent) {
    event.preventDefault();
    event.stopPropagation();
  }

  function onModalDragLeave() {
    dragCounter -= 1;
    if (dragCounter > 0) return;
    dragCounter = 0;
    isDragOver.value = false;
  }

  function onModalDrop(event: DragEvent) {
    event.preventDefault();
    event.stopPropagation();
    dragCounter = 0;
    isDragOver.value = false;
    if (props.localOnly) return;
    const droppedFiles = event.dataTransfer?.files;
    if (droppedFiles?.length) {
      addFilesToQueue([...droppedFiles]);
    }
  }

  function onWindowDragOver(event: DragEvent) {
    event.preventDefault();
  }

  window.addEventListener('dragover', onWindowDragOver);
  onBeforeUnmount(() => {
    invalidateUploadSession();
    uploadRulesRequest += 1;
    window.removeEventListener('dragover', onWindowDragOver);
  });

  function handleConfirm() {
    if (
      props.localOnly ||
      uploading.value ||
      selectedFiles.value.length === 0 ||
      !selectedFiles.value.every((file) => canSelect(file))
    )
      return;
    onSelect(selectedFiles.value);
    modalApi.close();
  }

  watch(
    () => modalApi.getData(),
    () => {
      clearSelection();
      searchKeyword.value = '';
      categoryFilter.value = '';
      currentPage.value = 1;
    },
  );

  return {
    Modal,
    acceptMimeFilter,
    cancelTask,
    categoryFilter,
    categoryOptions,
    clearCompletedTasks,
    clearErrors,
    currentPage,
    effectiveMaxFileSize,
    effectiveUploadVisibility,
    errorCount,
    files,
    handleCategoryChange,
    handleConfirm,
    handleCustomUpload,
    handleFileClick,
    handlePageChange,
    handleSearch,
    isDragOver,
    isImage,
    loadFiles,
    loadUploadRules,
    loading,
    modalApi,
    onModalDragEnter,
    onModalDragLeave,
    onModalDragOver,
    onModalDrop,
    openPreview,
    pageSize,
    previewUrl,
    previewVisible,
    resolvedEndpoint,
    retryAllErrors,
    retryTask,
    searchKeyword,
    selectedFiles,
    selectedIds,
    selectedUploadVisibility,
    showCategoryFilter,
    supportedUploadVisibilities,
    snapshotUploadSelection,
    total,
    uploadRulesLoading,
    uploadTasks,
    uploading,
    uploadingCount,
    viewMode,
    getPreviewUrl,
  };
}
