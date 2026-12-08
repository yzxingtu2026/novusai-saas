<script lang="ts" setup>
/**
 * Storage Credential Form
 * 存储凭证表单
 *
 * Dynamically renders credential fields based on the selected storage driver.
 * 根据选中的存储驱动动态渲染对应的凭证字段。
 * Supports 4 cloud storage drivers: s3, aliyun-oss, qiniu-kodo, tencent-cos.
 * 支持 4 种云存储驱动：s3、aliyun-oss、qiniu-kodo、tencent-cos。
 * Shared between admin and tenant storage config pages.
 * 管理端和企业端存储配置页面共用。
 */
import { computed, reactive, watch } from 'vue';

import { Form, FormItem, Input, InputPassword, Switch } from 'ant-design-vue';

import { $t } from '#/locales';

defineOptions({ name: 'StorageCredentialForm' });

const props = withDefaults(
  defineProps<{
    disabled?: boolean;
    driver: null | string;
    storedCredentialKeys?: string[];
    value?: CredentialValue;
  }>(),
  {
    disabled: false,
    storedCredentialKeys: () => [],
    value: () => ({ root_path: '', base_url: '', options: {} }),
  },
);

const emit = defineEmits<{
  'update:value': [value: CredentialValue];
}>();

interface CredentialValue {
  root_path: string;
  base_url: string;
  options: Record<string, unknown>;
}

type CredentialFieldValue = boolean | number | string | undefined;

const formState = reactive<Record<string, CredentialFieldValue>>({});

function getTextFieldValue(key: string): number | string | undefined {
  const value = formState[key];
  return typeof value === 'boolean' ? undefined : value;
}

function setCredentialFieldValue(key: string, value: CredentialFieldValue) {
  formState[key] = value;
  const { root_path, base_url, ...rest } = formState;
  const options = Object.fromEntries(
    Object.entries(rest).filter(([fieldKey, optionValue]) => {
      const field = fieldsByDriver.value.find((item) => item.key === fieldKey);
      return (
        field &&
        optionValue !== undefined &&
        (optionValue !== '' || field.type === 'text')
      );
    }),
  );
  emit('update:value', {
    root_path: (root_path as string) || '',
    base_url: (base_url as string) || '',
    options,
  });
}

function getFieldHint(key: string) {
  if (props.storedCredentialKeys.includes(key)) {
    return $t('shared.storage.field.credentialConfigured');
  }
  if (props.driver === 'qiniu-kodo' && key === 'base_url') {
    return formState.is_private === true
      ? $t('shared.storage.field.qiniuPrivateDownloadDomainHint')
      : $t('shared.storage.field.qiniuDownloadDomainHint');
  }
  return undefined;
}

// Sync external props.value → internal formState / 同步外部 props.value → 内部 formState
watch(
  () => props.value,
  (val) => {
    if (!val) return;
    // Clean up old keys in formState that no longer belong to new value, prevent stale state / 先清理 formState 中不再属于新值的旧 key，防止脏状态残留
    const newKeys = new Set([
      'base_url',
      'root_path',
      ...Object.keys(val.options || {}),
    ]);
    Object.keys(formState).forEach((key) => {
      if (!newKeys.has(key)) {
        delete formState[key];
      }
    });
    formState.root_path = val.root_path || '';
    formState.base_url = val.base_url || '';
    const opts = val.options || {};
    Object.keys(opts).forEach((k) => {
      const v = opts[k];
      if (
        typeof v === 'string' ||
        typeof v === 'number' ||
        typeof v === 'boolean'
      ) {
        formState[k] = v;
      }
    });
  },
  { immediate: true, deep: true },
);

interface FieldDef {
  key: string;
  label: string;
  type: 'access-key' | 'boolean' | 'password' | 'text';
  required?: boolean;
  placeholder?: string;
}

const fieldsByDriver = computed<FieldDef[]>(() => {
  const d = props.driver;
  if (!d || d === 'local') return [];

  const common: FieldDef[] = [
    {
      key: 'root_path',
      label: 'shared.storage.field.bucket',
      type: 'text',
      required: true,
      placeholder: 'my-bucket',
    },
    {
      key: 'base_url',
      label: 'shared.storage.field.baseUrl',
      type: 'text',
      required: d === 'qiniu-kodo' && formState.is_private !== true,
      placeholder: 'https://cdn.example.com',
    },
  ];

  if (d === 's3') {
    return [
      ...common,
      {
        key: 'access_key_id',
        label: 'shared.storage.field.accessKeyId',
        type: 'access-key',
        required: true,
      },
      {
        key: 'secret_access_key',
        label: 'shared.storage.field.secretAccessKey',
        type: 'password',
        required: true,
      },
      {
        key: 'region',
        label: 'shared.storage.field.region',
        type: 'text',
        placeholder: 'us-east-1',
      },
      {
        key: 'endpoint_url',
        label: 'shared.storage.field.endpointUrl',
        type: 'text',
        placeholder: 'https://s3.amazonaws.com',
      },
      {
        key: 'prefix',
        label: 'shared.storage.field.prefix',
        type: 'text',
      },
    ];
  }

  if (d === 'aliyun-oss') {
    return [
      ...common,
      {
        key: 'access_key_id',
        label: 'shared.storage.field.accessKeyId',
        type: 'access-key',
        required: true,
      },
      {
        key: 'access_key_secret',
        label: 'shared.storage.field.accessKeySecret',
        type: 'password',
        required: true,
      },
      {
        key: 'endpoint',
        label: 'shared.storage.field.endpoint',
        type: 'text',
        placeholder: 'oss-cn-hangzhou.aliyuncs.com',
      },
      {
        key: 'region',
        label: 'shared.storage.field.region',
        type: 'text',
        placeholder: 'cn-hangzhou',
      },
      {
        key: 'prefix',
        label: 'shared.storage.field.prefix',
        type: 'text',
      },
    ];
  }

  if (d === 'qiniu-kodo') {
    return [
      ...common,
      {
        key: 'access_key',
        label: 'shared.storage.field.accessKeyId',
        type: 'access-key',
        required: true,
      },
      {
        key: 'secret_key',
        label: 'shared.storage.field.secretKey',
        type: 'password',
        required: true,
      },
      {
        key: 'prefix',
        label: 'shared.storage.field.prefix',
        type: 'text',
      },
      {
        key: 'is_private',
        label: 'shared.storage.field.isPrivate',
        type: 'boolean',
      },
    ];
  }

  if (d === 'tencent-cos') {
    return [
      ...common,
      {
        key: 'secret_id',
        label: 'shared.storage.field.secretId',
        type: 'access-key',
        required: true,
      },
      {
        key: 'secret_key',
        label: 'shared.storage.field.secretKey',
        type: 'password',
        required: true,
      },
      {
        key: 'region',
        label: 'shared.storage.field.region',
        type: 'text',
        placeholder: 'ap-guangzhou',
      },
      {
        key: 'prefix',
        label: 'shared.storage.field.prefix',
        type: 'text',
      },
    ];
  }

  // Unknown driver fallback: only show common fields / 未知驱动兜底：只显示通用字段
  return common;
});

// Clean up old fields not belonging to current driver on driver switch / 驱动切换时清理不属于当前驱动的旧字段
watch(
  () => props.driver,
  () => {
    const validKeys = new Set(fieldsByDriver.value.map((f) => f.key));
    Object.keys(formState).forEach((key) => {
      if (!validKeys.has(key)) {
        delete formState[key];
      }
    });
  },
);
</script>

<template>
  <Form layout="vertical" :disabled="disabled" autocomplete="off">
    <template v-for="field in fieldsByDriver" :key="field.key">
      <FormItem
        :label="$t(field.label)"
        :required="field.required"
        :extra="getFieldHint(field.key)"
      >
        <Switch
          v-if="field.type === 'boolean'"
          :checked="Boolean(formState[field.key])"
          @update:checked="(value) => setCredentialFieldValue(field.key, value)"
        />
        <InputPassword
          v-else-if="field.type === 'password'"
          :value="getTextFieldValue(field.key)"
          :placeholder="field.placeholder || ''"
          autocomplete="new-password"
          @update:value="(value) => setCredentialFieldValue(field.key, value)"
        />
        <Input
          v-else
          :value="getTextFieldValue(field.key)"
          :placeholder="field.placeholder || ''"
          autocomplete="new-password"
          @update:value="(value) => setCredentialFieldValue(field.key, value)"
        />
      </FormItem>
    </template>
    <div
      v-if="!driver || driver === 'local'"
      class="py-4 text-center text-muted-foreground"
    >
      {{ $t('shared.storage.selectDriverFirst') }}
    </div>
  </Form>
</template>
