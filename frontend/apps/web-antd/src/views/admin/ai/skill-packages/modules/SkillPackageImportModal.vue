<script lang="ts" setup>
import { ref } from 'vue';

import { Button, Modal, Select } from 'ant-design-vue';

import { FilePicker } from '#/components/business/file-picker';
import { $t } from '#/locales';

interface Props {
  conflictMode: 'rename' | 'skip';
  importing: boolean;
  onImportFile: (file: File) => Promise<boolean>;
  open: boolean;
}

const props = defineProps<Props>();
const emit = defineEmits<{
  'update:conflictMode': [value: 'rename' | 'skip'];
  'update:open': [value: boolean];
}>();

const picker = ref<InstanceType<typeof FilePicker> | null>(null);

function updateOpen(value: boolean) {
  emit('update:open', value);
}

function updateConflictMode(value: 'rename' | 'skip') {
  emit('update:conflictMode', value);
}
</script>

<template>
  <Modal
    :open="props.open"
    :title="$t('admin.ai.skillPackage.importBtn')"
    :footer="null"
    :destroy-on-close="true"
    width="520px"
    @update:open="updateOpen"
  >
    <div class="flex flex-col gap-3 py-2">
      <div class="flex gap-4">
        <div class="flex flex-1 flex-col gap-1">
          <span class="text-xs font-medium text-muted-foreground">
            {{ $t('admin.ai.skillPackage.importConflictMode') }}
          </span>
          <Select
            :value="props.conflictMode"
            size="small"
            :options="[
              {
                label: $t('admin.ai.skillPackage.importConflictRename'),
                value: 'rename',
              },
              {
                label: $t('admin.ai.skillPackage.importConflictSkip'),
                value: 'skip',
              },
            ]"
            @update:value="
              (value) =>
                updateConflictMode((value ?? 'rename') as 'rename' | 'skip')
            "
          />
        </div>
      </div>
      <Button :loading="props.importing" @click="picker?.open()">
        {{ $t('admin.ai.skillPackage.importDragText') }}
      </Button>
      <FilePicker
        ref="picker"
        local-only
        accept=".json"
        :max-file-size="Number.MAX_SAFE_INTEGER"
        @local-select="(files) => files[0] && props.onImportFile(files[0])"
      />
    </div>
  </Modal>
</template>
