<script setup lang="ts">
import type { AttachmentInfo } from '#/types/attachment';

import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useRoute } from 'vue-router';

import { IconifyIcon } from '@vben/icons';

import { Button, Form, Image } from 'ant-design-vue';

import { getAttachmentPreviewUrlApi as previewAdmin } from '#/api/admin/attachment';
import { getAttachmentPreviewUrlApi as previewTenant } from '#/api/tenant/attachment';
import { FilePicker } from '#/components/business/file-picker';
import { $t } from '#/locales';
import { brandImageUrl } from '#/utils/brand-images';
import { toAbsoluteApiUrl } from '#/utils/image';

import { resolveFilePickerEndpoint } from '../file-picker/file-picker-contracts';

const props = withDefaults(
  defineProps<{
    /** Allowed file types, passed to FilePicker's accept (e.g. 'image/*', 'image/png') / 允许的文件类型，传给 FilePicker 的 accept（如 'image/*', 'image/png'） */
    accept?: string;
    /** Whether to show only image type files / 是否仅显示图片类型文件 */
    imageOnly?: boolean;
    /** Current value: canonical attachment ID / 当前值：规范附件 ID */
    modelValue?: string;
    /** Provided only if the selected attachment matches the saved configuration. */
    savedKey?: string;
  }>(),
  {
    accept: 'image/*',
    imageOnly: true,
    modelValue: '',
    savedKey: '',
  },
);

const emit = defineEmits<{ (e: 'update:modelValue', v: string): void }>();

const filePickerRef = ref<InstanceType<typeof FilePicker>>();
const route = useRoute();
const endpoint = computed(() =>
  resolveFilePickerEndpoint(undefined, route.path),
);
const attachmentId = computed(() => {
  const value = props.modelValue.trim();
  return /^[1-9]\d{0,9}$/u.test(value) ? value : '';
});
const savedBrandUrl = computed(() => {
  const key = props.savedKey;
  if (endpoint.value === 'admin') {
    if (!['logo_dark', 'site_favicon', 'site_logo'].includes(key)) return '';
    return brandImageUrl('platform', attachmentId.value);
  }
  if (
    ![
      'tenant_favicon',
      'tenant_login_bg',
      'tenant_logo',
      'tenant_logo_dark',
    ].includes(key)
  )
    return '';
  return brandImageUrl('tenant', attachmentId.value);
});
const previewVisible = ref(false);
const thumbnailUrl = ref('');
const previewUrl = computed(() =>
  previewVisible.value ? thumbnailUrl.value : '',
);
const selected = ref<{ endpoint: string; id: string; url: string }>();
let request = 0;
let refreshed = false;

function previewImageUrl(value: null | string | undefined) {
  const url = value?.trim();
  if (!url || !/^(?:https?:\/\/|\/(?![\\/]))/iu.test(url)) return '';
  return toAbsoluteApiUrl(url);
}

async function loadPreview(refresh = false) {
  const current = ++request;
  const id = attachmentId.value;
  previewVisible.value = false;
  thumbnailUrl.value = '';
  refreshed = refresh;
  if (!id) return;
  if (!refresh) {
    const picked = selected.value;
    thumbnailUrl.value =
      savedBrandUrl.value ||
      (picked?.id === id && picked.endpoint === endpoint.value
        ? picked.url
        : '');
    if (thumbnailUrl.value) return;
  }

  try {
    const preview = endpoint.value === 'admin' ? previewAdmin : previewTenant;
    const result = await preview(
      Number(id),
      { expires: 300 },
      {
        showCodeMessage: false,
        showErrorMessage: false,
      },
    );
    if (current === request) thumbnailUrl.value = previewImageUrl(result.url);
  } catch {
    // Authorization failure must never fall back to an anonymous attachment URL.
  }
}

function handleImageError() {
  previewVisible.value = false;
  if (refreshed) {
    thumbnailUrl.value = '';
    return;
  }
  void loadPreview(true);
}

watch([attachmentId, endpoint, savedBrandUrl, selected], () => loadPreview(), {
  immediate: true,
});
onBeforeUnmount(() => {
  request++;
});

function openPreview() {
  if (thumbnailUrl.value) {
    previewVisible.value = true;
  } else {
    void loadPreview(true);
  }
}

function openPicker() {
  filePickerRef.value?.open();
}

function handleSelect(files: AttachmentInfo[]) {
  const file = files[0];
  if (!file) return;
  const id = String(file.id);
  selected.value = {
    endpoint: endpoint.value,
    id,
    url: previewImageUrl(file.previewUrl),
  };
  emit('update:modelValue', id);
}

function handleRemove() {
  selected.value = undefined;
  emit('update:modelValue', '');
}
</script>

<template>
  <div class="flex items-start gap-3">
    <!-- Selected image preview card / 已选图片预览卡片 -->
    <div
      v-if="attachmentId"
      class="group relative size-[120px] overflow-hidden rounded-lg border border-border"
    >
      <img
        v-if="thumbnailUrl"
        :key="thumbnailUrl"
        loading="lazy"
        :src="thumbnailUrl"
        @error="handleImageError"
        :alt="$t('shared.common.preview')"
        class="size-full cursor-pointer object-contain"
        @click="previewVisible = true"
      />
      <span
        v-else
        class="grid size-full place-items-center text-muted-foreground"
      >
        <IconifyIcon icon="lucide:image" />
      </span>
      <!-- Hover overlay: zoom / delete buttons / hover 遮罩：放大 / 删除按钮 -->
      <div
        class="absolute inset-0 flex items-center justify-center gap-2 bg-black/40 opacity-0 transition-opacity duration-200 group-hover:opacity-100"
      >
        <Button
          type="text"
          size="small"
          class="!size-8 !min-w-0 !rounded-full !bg-white/20 !text-white hover:!bg-white/40"
          @click="openPreview"
        >
          <IconifyIcon icon="lucide:zoom-in" class="text-sm" />
        </Button>
        <Button
          type="text"
          size="small"
          class="!size-8 !min-w-0 !rounded-full !bg-white/20 !text-white hover:!bg-white/40"
          @click="handleRemove"
        >
          <IconifyIcon icon="lucide:trash-2" class="text-sm" />
        </Button>
      </div>
    </div>

    <!-- Select / change button / 选择 / 更换按钮 -->
    <Button @click="openPicker">
      <template #icon>
        <IconifyIcon icon="lucide:image-plus" />
      </template>
      {{
        attachmentId ? $t('shared.common.change') : $t('shared.common.select')
      }}
    </Button>

    <!--
      Wrap FilePicker and Image with Form.ItemRest,
      prevents Ant Design Form.Item from mistakenly collecting internal form controls (Upload/Input) causing warnings
      用 Form.ItemRest 包裹 FilePicker 和 Image，
      防止 Ant Design Form.Item 误收集内部表单控件（Upload/Input）导致警告
    -->
    <Form.ItemRest>
      <FilePicker
        ref="filePickerRef"
        :accept="accept"
        :image-only="imageOnly"
        visibility="public"
        @select="handleSelect"
      />

      <!-- Hidden Image component, only used to control antd image preview modal / 隐藏的 Image 组件，仅用于控制 antd 图片预览弹窗 -->
      <Image
        v-if="previewUrl"
        :src="previewUrl"
        :preview="{
          visible: previewVisible,
          onVisibleChange: (v: boolean) => (previewVisible = v),
        }"
        class="hidden"
        @error="handleImageError"
      />
    </Form.ItemRest>
  </div>
</template>
