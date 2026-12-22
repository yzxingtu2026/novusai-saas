<script setup lang="ts">
import type { FilePickerProps } from './types';

import type { AttachmentInfo } from '#/types/attachment';

import { computed, ref } from 'vue';

import { IconifyIcon } from '@vben/icons';

import {
  Button,
  Checkbox,
  Col,
  Image,
  Input,
  message,
  Pagination,
  Progress,
  Row,
  Select,
  Spin,
  Tag,
  Tooltip,
  Upload,
} from 'ant-design-vue';

import { $t } from '#/locales';
import { formatDate } from '#/utils/common';
import { formatFileSize, getFileIcon } from '#/utils/file';

import { selectLocalFiles } from './local-file-selection';
import { useFilePickerCore } from './use-file-picker-core';

defineOptions({ name: 'FilePicker' });

const props = withDefaults(defineProps<FilePickerProps>(), {
  accept: '*',
  businessType: undefined,
  endpoint: undefined,
  imageOnly: false,
  localOnly: false,
  maxConcurrency: 3,
  maxCount: 10,
  maxFileSize: 100 * 1024 * 1024,
  maxRetries: 2,
  multiple: false,
  selectionVisibility: undefined,
  tenantId: undefined,
  uploadVisibilityOptions: false,
  visibility: 'private',
});

const emit = defineEmits<{
  (e: 'select', files: AttachmentInfo[]): void;
  (e: 'localSelect', files: File[]): void;
}>();

const {
  Modal,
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
  getPreviewUrl,
  handleCategoryChange,
  handleConfirm,
  handleCustomUpload,
  handleFileClick,
  handlePageChange,
  handleSearch,
  isDragOver,
  isImage,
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
  retryAllErrors,
  retryTask,
  searchKeyword,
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
} = useFilePickerCore({
  onSelect: (files) => emit('select', files),
  props,
});

const filesWithPreview = computed(() =>
  files.value.map((file) => ({
    file,
    previewSrc: getPreviewUrl(file),
  })),
);

const localInput = ref<HTMLInputElement | null>(null);
const localFiles = ref<File[]>([]);
const localDragOver = ref(false);

function addLocalFiles(incoming: File[]) {
  const result = selectLocalFiles(localFiles.value, incoming, {
    accept: props.accept,
    imageOnly: props.imageOnly,
    maxCount: props.maxCount,
    maxFileSize: props.maxFileSize,
    multiple: props.multiple,
    translate: $t,
  });
  localFiles.value = result.files;
  for (const error of result.rejected) message.error(error);
}

function onLocalInputChange(event: Event) {
  const input = event.target as HTMLInputElement;
  addLocalFiles([...(input.files ?? [])]);
  input.value = '';
}

function onLocalDrop(event: DragEvent) {
  event.preventDefault();
  localDragOver.value = false;
  addLocalFiles([...(event.dataTransfer?.files ?? [])]);
}

function confirmLocalFiles() {
  if (localFiles.value.length === 0) return;
  const selection = [...localFiles.value];
  localFiles.value = [];
  emit('localSelect', selection);
  modalApi.close();
}

function openPicker() {
  localFiles.value = [];
  localDragOver.value = false;
  if (localInput.value) localInput.value.value = '';
  modalApi.open();
}

defineExpose({
  close: () => modalApi.close(),
  open: openPicker,
});
</script>

<template>
  <Modal
    :title="$t('shared.filePicker.title')"
    :z-index="2001"
    :footer="multiple || localOnly"
    header-class="shrink-0 !pr-20"
    content-class="min-h-0 overflow-y-auto"
    footer-class="shrink-0 justify-between gap-2 px-4 py-3"
    :fullscreen-button="true"
    class="w-[1100px] max-w-[95vw]"
  >
    <template #title>
      <div class="flex min-w-0 items-center gap-2">
        <span class="min-w-0 truncate" :title="$t('shared.filePicker.title')">
          {{ $t('shared.filePicker.title') }}
        </span>
        <Button
          v-if="multiple"
          type="primary"
          size="small"
          class="shrink-0"
          :disabled="
            localOnly
              ? localFiles.length === 0
              : uploading || selectedIds.size === 0
          "
          @mousedown.stop
          @click.stop="localOnly ? confirmLocalFiles() : handleConfirm()"
        >
          <span>{{ $t('shared.filePicker.confirmSelection') }}</span>
          <span v-if="(localOnly ? localFiles.length : selectedIds.size) > 0">
            ({{ localOnly ? localFiles.length : selectedIds.size }})
          </span>
        </Button>
      </div>
    </template>
    <div v-if="localOnly" class="flex min-h-[320px] flex-col gap-4">
      <div
        class="upload-dropzone group flex min-h-[150px] cursor-pointer items-center gap-5 rounded-xl px-6 py-5"
        :class="{ 'border-primary bg-primary/5': localDragOver }"
        role="button"
        tabindex="0"
        @keydown.enter.prevent="localInput?.click()"
        @keydown.space.prevent="localInput?.click()"
        @click="localInput?.click()"
        @dragenter.prevent="localDragOver = true"
        @dragover.prevent
        @dragleave.prevent="localDragOver = false"
        @drop="onLocalDrop"
      >
        <div
          class="fp-drop-icon flex size-14 shrink-0 items-center justify-center rounded-2xl shadow-lg"
        >
          <IconifyIcon icon="lucide:cloud-upload" class="size-7 text-white" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-[15px] font-semibold text-foreground">
            {{ $t('shared.filePicker.localSelectHint') }}
          </span>
          <span
            v-if="maxFileSize < Number.MAX_SAFE_INTEGER"
            class="text-[13px] text-muted-foreground"
          >
            {{
              $t('shared.filePicker.maxSizeHint', {
                size: formatFileSize(maxFileSize),
              })
            }}
          </span>
        </div>
        <input
          ref="localInput"
          type="file"
          class="hidden"
          :accept="accept"
          :multiple="multiple"
          @click.stop
          @change="onLocalInputChange"
        />
      </div>
      <div v-if="localFiles.length > 0" class="flex flex-col gap-1">
        <div
          v-for="(file, index) in localFiles"
          :key="`${file.name}-${file.lastModified}-${index}`"
          class="flex items-center gap-3 rounded-lg border border-border/60 px-3 py-2"
        >
          <IconifyIcon
            :icon="getFileIcon(file.name, file.type)"
            class="text-lg"
          />
          <span class="min-w-0 flex-1 truncate" :title="file.name">{{
            file.name
          }}</span>
          <span class="text-xs text-muted-foreground">{{
            formatFileSize(file.size)
          }}</span>
          <Button type="text" size="small" @click="localFiles.splice(index, 1)">
            <IconifyIcon icon="lucide:x" />
          </Button>
        </div>
      </div>
    </div>
    <div
      v-else
      class="relative flex min-h-[520px] flex-col"
      @dragenter.prevent="onModalDragEnter"
      @dragover.prevent="onModalDragOver"
      @dragleave="onModalDragLeave"
      @drop.capture="onModalDrop"
    >
      <!-- Full modal drag overlay / 全弹窗拖拽覆盖层 -->
      <Transition name="fp-overlay">
        <div
          v-if="isDragOver"
          class="pointer-events-none absolute inset-0 z-50 flex flex-col items-center justify-center gap-5 rounded-xl border-[3px] border-dashed border-primary/80 bg-primary/[0.04] backdrop-blur-sm"
        >
          <div
            class="fp-drop-icon flex size-20 items-center justify-center rounded-3xl shadow-xl"
          >
            <IconifyIcon
              icon="lucide:cloud-upload"
              class="size-10 text-white"
            />
          </div>
          <div class="flex flex-col items-center gap-1.5 text-center">
            <span class="text-center text-xl font-bold text-foreground">
              {{ $t('shared.filePicker.releaseToUpload') }}
            </span>
            <span class="text-center text-sm text-muted-foreground">
              {{ $t('shared.filePicker.dropFilesAnywhere') }}
            </span>
          </div>
        </div>
      </Transition>

      <!-- ========= Upper section: Upload + Queue / 上半区：上传 + 队列 ========= -->
      <div class="border-b border-border/60 pb-4">
        <div v-if="uploadVisibilityOptions" class="mb-3 flex flex-col gap-2">
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span class="text-sm font-medium">
              {{ $t('shared.filePicker.visibilityLabel') }}
            </span>
            <Select
              v-if="supportedUploadVisibilities.length > 0"
              v-model:value="selectedUploadVisibility"
              :disabled="supportedUploadVisibilities.length === 1"
              :aria-label="$t('shared.filePicker.visibilityLabel')"
              :placeholder="$t('shared.filePicker.visibilityPlaceholder')"
              :options="
                supportedUploadVisibilities.map((value) => ({
                  label: $t(
                    value === 'private'
                      ? 'shared.filePicker.visibilityPrivate'
                      : 'shared.filePicker.visibilityPublic',
                  ),
                  value,
                }))
              "
              class="w-40"
            />
          </div>
          <p
            v-if="uploadRulesLoading"
            class="text-sm text-muted-foreground"
            role="status"
          >
            {{ $t('shared.filePicker.visibilityLoading') }}
          </p>
          <div
            v-else-if="supportedUploadVisibilities.length === 0"
            class="flex flex-wrap items-center gap-2 text-sm text-muted-foreground"
          >
            <span role="status">{{
              $t('shared.filePicker.visibilityUnavailable')
            }}</span>
            <Button type="link" size="small" @click="loadUploadRules">
              {{ $t('shared.common.retry') }}
            </Button>
          </div>
          <p
            v-else-if="!effectiveUploadVisibility"
            class="text-sm text-muted-foreground"
            role="status"
          >
            {{ $t('shared.filePicker.visibilityRequired') }}
          </p>
          <p
            v-if="
              selectedUploadVisibility === 'public' ||
              (supportedUploadVisibilities.length === 1 &&
                supportedUploadVisibilities[0] === 'public')
            "
            class="flex items-start gap-1.5 text-sm text-amber-700 dark:text-amber-400"
          >
            <IconifyIcon
              icon="lucide:triangle-alert"
              class="mt-0.5 size-4 shrink-0"
            />
            {{ $t('shared.filePicker.publicVisibilityWarning') }}
          </p>
        </div>

        <!-- Upload zone / 上传区 -->
        <div class="upload-dropzone group rounded-xl">
          <Upload.Dragger
            :custom-request="handleCustomUpload"
            :before-upload="snapshotUploadSelection"
            :disabled="!effectiveUploadVisibility"
            :accept="accept"
            :multiple="multiple"
            :show-upload-list="false"
            :open-file-dialog-on-click="true"
            class="!border-none !bg-transparent"
          >
            <div class="flex items-center gap-5 px-6 py-5">
              <div
                class="fp-drop-icon flex size-14 shrink-0 items-center justify-center rounded-2xl shadow-lg transition-transform duration-300 group-hover:-translate-y-0.5"
              >
                <IconifyIcon
                  icon="lucide:cloud-upload"
                  class="size-7 text-white"
                />
              </div>
              <div class="flex flex-col gap-0.5 text-left">
                <span class="text-[15px] font-semibold text-foreground">
                  {{ $t('shared.filePicker.dropToUpload') }}
                </span>
                <span class="text-[13px] text-muted-foreground">
                  {{ $t('shared.filePicker.orClickToSelect') }}
                  ·
                  {{
                    $t('shared.filePicker.maxSizeHint', {
                      size: formatFileSize(effectiveMaxFileSize),
                    })
                  }}
                </span>
              </div>
            </div>
          </Upload.Dragger>
        </div>

        <!-- Upload task queue / 上传任务队列 -->
        <Transition name="fp-slide">
          <div
            v-if="uploadTasks.length > 0"
            class="mt-3 overflow-hidden rounded-xl border border-border/60 bg-card"
          >
            <div
              class="flex items-center justify-between border-b border-border/40 bg-muted/30 px-4 py-2.5"
            >
              <span class="text-xs font-semibold text-muted-foreground">
                {{
                  $t('shared.filePicker.uploadingTitle', {
                    count: uploadingCount,
                    total: uploadTasks.length,
                  })
                }}
              </span>
              <span class="flex items-center gap-1">
                <template v-if="errorCount > 0">
                  <Button
                    type="link"
                    size="small"
                    danger
                    @click="retryAllErrors"
                  >
                    {{ $t('shared.filePicker.retryAll') }}
                  </Button>
                  <Button type="link" size="small" @click="clearErrors">
                    {{ $t('shared.filePicker.clearErrors') }}
                  </Button>
                </template>
                <Button type="link" size="small" @click="clearCompletedTasks">
                  {{ $t('shared.filePicker.clearCompleted') }}
                </Button>
              </span>
            </div>
            <div class="max-h-[120px] overflow-y-auto">
              <TransitionGroup name="fp-task">
                <div
                  v-for="task in uploadTasks"
                  :key="task.uid"
                  class="flex items-center gap-3 px-4 py-2 transition-colors duration-150 hover:bg-muted/20"
                  :class="{ 'opacity-40': task.status === 'success' }"
                >
                  <IconifyIcon
                    :icon="getFileIcon(task.name, task.file.type)"
                    class="shrink-0 text-base text-muted-foreground"
                  />
                  <span
                    class="min-w-0 flex-1 truncate text-xs"
                    :title="task.name"
                  >
                    {{ task.name }}
                  </span>
                  <Tag
                    v-if="uploadVisibilityOptions"
                    :color="task.visibility === 'public' ? 'orange' : 'default'"
                    class="m-0 shrink-0"
                  >
                    {{
                      $t(
                        task.visibility === 'public'
                          ? 'shared.filePicker.visibilityPublic'
                          : 'shared.filePicker.visibilityPrivate',
                      )
                    }}
                  </Tag>
                  <span
                    class="shrink-0 text-[11px] text-muted-foreground"
                    :class="{ 'hidden sm:inline': uploadVisibilityOptions }"
                  >
                    {{ formatFileSize(task.size) }}
                  </span>
                  <div class="w-24 shrink-0">
                    <Progress
                      :percent="task.percent"
                      size="small"
                      :status="
                        task.status === 'error'
                          ? 'exception'
                          : task.status === 'success'
                            ? 'success'
                            : 'active'
                      "
                      :show-info="false"
                      :stroke-width="4"
                    />
                  </div>
                  <div class="flex w-6 shrink-0 justify-end">
                    <IconifyIcon
                      v-if="task.status === 'success'"
                      icon="lucide:check"
                      class="text-sm text-green-500"
                    />
                    <Tooltip
                      v-else-if="task.status === 'error'"
                      :title="task.error"
                    >
                      <Button
                        type="text"
                        size="small"
                        class="!size-5 !min-w-0"
                        @click="retryTask(task)"
                      >
                        <IconifyIcon
                          icon="lucide:rotate-ccw"
                          class="text-xs text-red-500"
                        />
                      </Button>
                    </Tooltip>
                    <Button
                      v-else-if="
                        task.status === 'pending' || task.status === 'uploading'
                      "
                      type="text"
                      size="small"
                      class="!size-5 !min-w-0"
                      @click="cancelTask(task)"
                    >
                      <IconifyIcon
                        icon="lucide:x"
                        class="text-xs text-muted-foreground"
                      />
                    </Button>
                  </div>
                </div>
              </TransitionGroup>
            </div>
          </div>
        </Transition>
      </div>

      <!-- ========= Lower section: File list / 下半区：文件列表 ========= -->
      <div class="flex flex-1 flex-col gap-3 pt-4">
        <!-- Toolbar / 工具栏 -->
        <div class="flex flex-wrap items-center gap-2.5 sm:flex-nowrap">
          <Input
            v-model:value="searchKeyword"
            :placeholder="$t('shared.filePicker.searchPlaceholder')"
            allow-clear
            class="w-full min-w-0 sm:max-w-[320px] sm:flex-1"
            @press-enter="handleSearch"
          >
            <template #prefix>
              <IconifyIcon icon="lucide:search" class="text-muted-foreground" />
            </template>
          </Input>

          <Select
            v-if="showCategoryFilter"
            v-model:value="categoryFilter"
            :options="categoryOptions"
            :placeholder="$t('shared.filePicker.allCategories')"
            class="w-32"
            @change="handleCategoryChange"
          />

          <div
            class="ml-auto flex gap-0.5 rounded-lg border border-border/60 p-0.5"
          >
            <Tooltip :title="$t('shared.filePicker.gridView')">
              <Button
                type="text"
                size="small"
                class="!rounded-md"
                :class="viewMode === 'grid' ? '!bg-accent' : ''"
                @click="viewMode = 'grid'"
              >
                <template #icon>
                  <IconifyIcon icon="lucide:layout-grid" class="text-sm" />
                </template>
              </Button>
            </Tooltip>
            <Tooltip :title="$t('shared.filePicker.listView')">
              <Button
                type="text"
                size="small"
                class="!rounded-md"
                :class="viewMode === 'list' ? '!bg-accent' : ''"
                @click="viewMode = 'list'"
              >
                <template #icon>
                  <IconifyIcon icon="lucide:list" class="text-sm" />
                </template>
              </Button>
            </Tooltip>
          </div>
        </div>

        <!-- File grid / list / 文件网格 / 列表 -->
        <Spin :spinning="loading" class="flex-1">
          <div class="min-h-[260px]">
            <!-- Grid -->
            <div v-if="viewMode === 'grid' && files.length > 0">
              <Row :gutter="[10, 10]">
                <Col
                  v-for="({ file, previewSrc }, idx) in filesWithPreview"
                  :key="file.id"
                  :xs="12"
                  :sm="8"
                  :md="6"
                  :lg="4"
                  :style="{ '--fp-i': idx }"
                >
                  <!-- File card: click entire card to select/deselect / 文件卡片：点击整张卡片即选中/取消选中 -->
                  <div
                    class="fp-card fp-fade-in group relative cursor-pointer rounded-lg border border-border/50 bg-card p-1.5 transition-all duration-200 hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-md"
                    :class="{
                      '!border-primary ring-2 ring-primary/20': selectedIds.has(
                        file.id,
                      ),
                    }"
                    @click="handleFileClick(file)"
                  >
                    <!-- Top-left: multi-select checkbox / 左上角：多选复选框 -->
                    <div v-if="multiple" class="absolute left-2.5 top-2.5 z-10">
                      <Checkbox :checked="selectedIds.has(file.id)" />
                    </div>

                    <!-- Selected state: top-right check badge / 选中状态：右上角勾选角标 -->
                    <div
                      v-if="selectedIds.has(file.id)"
                      class="absolute right-0 top-0 z-10"
                    >
                      <div
                        class="flex size-6 items-center justify-center rounded-bl-lg rounded-tr-lg bg-primary text-white"
                      >
                        <IconifyIcon icon="lucide:check" class="size-3.5" />
                      </div>
                    </div>

                    <!-- Preview area / 预览区 -->
                    <div
                      class="relative mb-1.5 flex h-[90px] items-center justify-center overflow-hidden rounded-md bg-muted/30"
                    >
                      <img
                        v-if="previewSrc"
                        :src="previewSrc"
                        :alt="file.name"
                        loading="lazy"
                        class="size-full object-cover"
                        @error="
                          ($event.target as HTMLImageElement).classList.add(
                            'hidden',
                          )
                        "
                      />
                      <IconifyIcon
                        v-if="!previewSrc"
                        :icon="getFileIcon(file.name, file.mimeType)"
                        class="size-10 text-muted-foreground/60"
                      />
                      <!-- Image zoom button: small button at bottom-right, doesn't block the image / 图片放大按钮：仅小按钮在右下角，不遮挡整个图片 -->
                      <button
                        v-if="isImage(file)"
                        class="absolute bottom-1.5 right-1.5 z-10 flex size-7 items-center justify-center rounded-full bg-black/50 text-white opacity-0 backdrop-blur-sm transition-all duration-200 hover:bg-black/70 group-hover:opacity-100"
                        :title="$t('shared.common.preview')"
                        @click.stop="openPreview(file)"
                      >
                        <IconifyIcon icon="lucide:zoom-in" class="size-3.5" />
                      </button>
                    </div>

                    <div class="px-0.5">
                      <div
                        class="truncate text-xs font-medium leading-tight"
                        :title="file.name"
                      >
                        {{ file.name.replace(/\.[^/.]+$/, '') }}
                      </div>
                      <div
                        class="mt-0.5 flex items-center justify-between text-[10px] text-muted-foreground"
                      >
                        <span>{{
                          file.mimeType?.split('/')[1]?.toUpperCase() || 'FILE'
                        }}</span>
                        <span>{{ formatFileSize(file.size) }}</span>
                      </div>
                    </div>
                  </div>
                </Col>
              </Row>
            </div>

            <!-- List -->
            <div
              v-else-if="viewMode === 'list' && files.length > 0"
              class="flex flex-col gap-1"
            >
              <!-- List item: click entire row to select/deselect / 列表项：点击整行选中/取消选中 -->
              <div
                v-for="{ file, previewSrc } in filesWithPreview"
                :key="file.id"
                class="group flex cursor-pointer items-center gap-3 rounded-lg border border-transparent px-3 py-2 transition-all duration-150 hover:border-border hover:bg-accent/40"
                :class="{
                  '!border-primary/50 bg-primary/5': selectedIds.has(file.id),
                }"
                @click="handleFileClick(file)"
              >
                <Checkbox v-if="multiple" :checked="selectedIds.has(file.id)" />
                <!-- Selected state icon (shown in single-select mode) / 选中状态图标（单选模式下显示） -->
                <IconifyIcon
                  v-if="!multiple && selectedIds.has(file.id)"
                  icon="lucide:circle-check"
                  class="size-4 shrink-0 text-primary"
                />
                <div
                  class="flex size-9 shrink-0 items-center justify-center overflow-hidden rounded-md bg-muted/40"
                >
                  <img
                    v-if="previewSrc"
                    :src="previewSrc"
                    loading="lazy"
                    class="size-full object-cover"
                    @error="
                      ($event.target as HTMLImageElement).classList.add(
                        'hidden',
                      )
                    "
                  />
                  <IconifyIcon
                    v-if="!previewSrc"
                    :icon="getFileIcon(file.name, file.mimeType)"
                    class="size-5 text-muted-foreground/60"
                  />
                </div>
                <div class="flex min-w-0 flex-1 flex-col">
                  <span
                    class="truncate text-sm font-medium"
                    :title="file.name"
                    >{{ file.name }}</span
                  >
                  <span class="text-xs text-muted-foreground">
                    {{ formatFileSize(file.size) }}
                    <span class="mx-1">&middot;</span>
                    <Tag
                      v-if="file.category"
                      :bordered="false"
                      size="small"
                      class="!text-[10px]"
                    >
                      {{ file.category }}
                    </Tag>
                  </span>
                </div>
                <span class="shrink-0 text-xs text-muted-foreground">
                  {{ formatDate(file.createdAt) }}
                </span>
                <!-- Preview button in list mode / 列表模式下的预览按钮 -->
                <button
                  v-if="isImage(file)"
                  class="flex size-7 shrink-0 items-center justify-center rounded-full text-muted-foreground opacity-0 transition-all duration-150 hover:bg-accent hover:text-foreground group-hover:opacity-100"
                  :title="$t('shared.common.preview')"
                  @click.stop="openPreview(file)"
                >
                  <IconifyIcon icon="lucide:zoom-in" class="size-3.5" />
                </button>
              </div>
            </div>

            <!-- Empty -->
            <div
              v-else-if="!loading && files.length === 0"
              class="flex min-h-[200px] flex-col items-center justify-center gap-3 py-12"
            >
              <IconifyIcon
                icon="lucide:inbox"
                class="size-14 text-muted-foreground/30"
              />
              <div class="text-sm font-medium text-muted-foreground">
                {{ $t('shared.filePicker.empty') }}
              </div>
              <div class="text-xs text-muted-foreground/60">
                {{ $t('shared.filePicker.emptyHint') }}
              </div>
            </div>
          </div>
        </Spin>

        <!-- Pagination / 分页 -->
        <div v-if="total > pageSize" class="flex justify-center">
          <Pagination
            :current="currentPage"
            :page-size="pageSize"
            :total="total"
            size="small"
            show-less-items
            @change="handlePageChange"
          />
        </div>
      </div>

      <!-- Image preview / 图片预览 -->
      <Image
        :src="previewUrl"
        :preview="{
          visible: previewVisible,
          onVisibleChange: (v: boolean) => (previewVisible = v),
        }"
        class="hidden"
      />
    </div>
    <!-- Modal footer stays outside the scrollable content / 底栏位于滚动内容区之外 -->
    <template #footer>
      <span class="min-w-0 flex-1 text-xs text-muted-foreground">
        <template v-if="(localOnly ? localFiles.length : selectedIds.size) > 0">
          {{
            $t('shared.filePicker.selectedCount', {
              count: localOnly ? localFiles.length : selectedIds.size,
            })
          }}
        </template>
      </span>
      <div class="flex shrink-0 gap-2">
        <Button @click="modalApi.close()">
          {{ $t('shared.common.cancel') }}
        </Button>
        <Button
          type="primary"
          :disabled="
            localOnly
              ? localFiles.length === 0
              : uploading || selectedIds.size === 0
          "
          @click="localOnly ? confirmLocalFiles() : handleConfirm()"
        >
          {{ $t('shared.filePicker.confirmSelection') }}
        </Button>
      </div>
    </template>
  </Modal>
</template>

<style scoped>
@keyframes fp-in {
  from {
    opacity: 0;
    transform: translateY(6px) scale(0.98);
  }

  to {
    opacity: 1;
    transform: none;
  }
}

.upload-dropzone {
  background: hsl(var(--primary) / 2%);
  border: 1.5px dashed hsl(var(--primary) / 30%);
  transition: all 0.25s cubic-bezier(0.4, 0, 0.2, 1);
}

.upload-dropzone:hover {
  background: hsl(var(--primary) / 5%);
  border-color: hsl(var(--primary) / 60%);
}

.upload-dropzone :deep(.ant-upload-drag) {
  padding: 0 !important;
  background: transparent !important;
  border: none !important;
}

.upload-dropzone :deep(.ant-upload-btn) {
  padding: 0 !important;
}

/* === Gradient icon / 渐变图标 === */
.fp-drop-icon {
  background: linear-gradient(
    135deg,
    hsl(var(--primary)) 0%,
    hsl(var(--primary) / 75%) 100%
  );
}

/* === Grid card staggered fade-in / 网格卡片交错淡入 === */
.fp-fade-in {
  animation: fp-in 0.3s cubic-bezier(0.4, 0, 0.2, 1) both;
  animation-delay: calc(var(--fp-i, 0) * 25ms);
}

/* === Drag overlay / 拖拽覆盖层 === */
.fp-overlay-enter-active {
  transition: all 0.2s ease-out;
}

.fp-overlay-leave-active {
  transition: all 0.15s ease-in;
}

.fp-overlay-enter-from,
.fp-overlay-leave-to {
  opacity: 0;
}

/* === Upload queue animation / 上传队列动画 === */
.fp-slide-enter-active {
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
}

.fp-slide-leave-active {
  transition: all 0.2s ease-in;
}

.fp-slide-enter-from,
.fp-slide-leave-to {
  max-height: 0;
  margin-top: 0;
  opacity: 0;
}

.fp-task-enter-active {
  transition: all 0.25s ease-out;
}

.fp-task-leave-active {
  transition: all 0.15s ease-in;
}

.fp-task-enter-from {
  opacity: 0;
  transform: translateX(-8px);
}

.fp-task-leave-to {
  opacity: 0;
  transform: translateX(8px);
}

.fp-task-move {
  transition: transform 0.25s ease;
}

/* === Upload zone: gradient border + drag activation / 上传区：渐变边框 + 拖拽激活 === */
</style>
