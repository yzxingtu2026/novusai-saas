<script lang="ts" setup>
import { ref } from 'vue';

import { Button, Modal } from 'ant-design-vue';

import { FilePicker } from '#/components/business/file-picker';
import { $t } from '#/locales';

interface Props {
  onUpload: (file: File) => Promise<void>;
  open: boolean;
  uploading: boolean;
}

const props = defineProps<Props>();
const emit = defineEmits<{
  'update:open': [value: boolean];
}>();

const picker = ref<InstanceType<typeof FilePicker> | null>(null);

function updateOpen(value: boolean) {
  emit('update:open', value);
}
</script>

<template>
  <Modal
    :open="props.open"
    :title="$t('admin.ai.skillPackage.uploadZip')"
    :footer="null"
    :destroy-on-close="true"
    width="520px"
    @update:open="updateOpen"
  >
    <div class="py-2">
      <Button :loading="props.uploading" @click="picker?.open()">
        {{ $t('admin.ai.skillPackage.uploadDragText') }}
      </Button>
      <FilePicker
        ref="picker"
        local-only
        accept=".zip"
        :max-file-size="Number.MAX_SAFE_INTEGER"
        @local-select="(files) => files[0] && props.onUpload(files[0])"
      />
    </div>
  </Modal>
</template>
