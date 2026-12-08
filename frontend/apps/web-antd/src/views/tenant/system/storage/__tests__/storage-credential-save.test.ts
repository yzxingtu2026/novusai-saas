// @vitest-environment happy-dom
// Test type: behavioral
import { flushPromises, mount } from '@vue/test-utils';

import { useAccessStore } from '@vben/stores';

import { Button, FormItem, Switch } from 'ant-design-vue';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import TenantStorage from '../index.vue';

const api = vi.hoisted(() => ({
  drivers: vi.fn(),
  status: vi.fn(),
  save: vi.fn(),
  probe: vi.fn(),
}));

vi.mock('#/api/tenant/configs', () => ({
  getTenantStorageDriversApi: api.drivers,
  getTenantStorageStatusApi: api.status,
  saveTenantStorageConfigApi: api.save,
  testTenantStorageConnectionApi: api.probe,
}));

vi.mock('#/components/business/storage-config', async (importOriginal) => ({
  ...(await importOriginal<
    typeof import('#/components/business/storage-config')
  >()),
  StorageDriverSelector: {
    name: 'StorageDriverSelector',
    emits: ['update:value'],
    template: '<div />',
  },
}));

vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('@vben/icons', () => ({ IconifyIcon: { template: '<i />' } }));

const initialCredentials = {
  root_path: 'fixture-bucket',
  base_url: '',
};

describe('tenant storage save', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    useAccessStore().setAccessCodes(['tenant_config:update']);
    api.drivers.mockReset().mockResolvedValue([
      { name: 's3', display_name: 'S3', is_available: true },
      { name: 'qiniu-kodo', display_name: 'Qiniu Kodo', is_available: true },
    ]);
    api.status.mockReset().mockResolvedValue({
      can_self_config: true,
      effective_driver: 's3',
      effective_mode: 'custom',
      tenant_storage_base_url: '',
      tenant_storage_driver: 's3',
      tenant_storage_options: {
        access_key_id: '****',
        nested: { token: '****' },
        region: 'fixture-region',
        secret_access_key: '****',
      },
      tenant_storage_root_path: initialCredentials.root_path,
    });
    api.save.mockReset().mockResolvedValue(undefined);
    api.probe.mockReset().mockResolvedValue({ success: true });
  });

  afterEach(() => setActivePinia(undefined));

  async function openStorage() {
    const wrapper = mount(TenantStorage);
    await flushPromises();
    return wrapper;
  }

  async function saveStorage(wrapper: Awaited<ReturnType<typeof openStorage>>) {
    const button = wrapper
      .findAllComponents(Button)
      .find((item) => item.text() === 'shared.storage.save');
    if (!button) throw new Error('Missing tenant storage save action');
    await button.trigger('click');
    await flushPromises();
    expect(api.save).toHaveBeenCalledTimes(1);
    return api.save.mock.calls[0]?.[0];
  }

  it('restores non-secret fields and keeps saved credentials blank', async () => {
    const wrapper = await openStorage();
    const form = wrapper.getComponent({ name: 'StorageCredentialForm' });
    expect(form.props('value').options).toEqual({ region: 'fixture-region' });
    expect(form.props('storedCredentialKeys')).toEqual([
      'access_key_id',
      'secret_access_key',
    ]);
    expect(await saveStorage(wrapper)).not.toHaveProperty(
      'tenant_storage_options',
    );
    wrapper.unmount();
  });

  it('blocks save and test while the driver directory fails, then retries', async () => {
    api.drivers.mockRejectedValueOnce(new Error('catalog unavailable'));
    const wrapper = await openStorage();
    expect(wrapper.text()).toContain('shared.storage.catalog.loadFailed');
    expect(
      wrapper
        .getComponent({ name: 'StorageCredentialForm' })
        .props('storedCredentialKeys'),
    ).toEqual(['access_key_id', 'secret_access_key']);
    const saveButton = wrapper
      .findAllComponents(Button)
      .find((item) => item.text() === 'shared.storage.save');
    const probeButton = wrapper
      .findAllComponents(Button)
      .find((item) => item.text() === 'shared.storage.testConnection');
    expect(saveButton?.props('disabled')).toBe(true);
    expect(probeButton?.props('disabled')).toBe(true);
    expect(api.save).not.toHaveBeenCalled();
    expect(api.probe).not.toHaveBeenCalled();

    const retryButton = wrapper
      .findAllComponents(Button)
      .find((item) => item.text() === 'shared.storage.catalog.retry');
    if (!retryButton) throw new Error('Missing retry action');
    await retryButton.trigger('click');
    await flushPromises();
    expect(api.drivers).toHaveBeenCalledTimes(2);
    expect(wrapper.text()).not.toContain('shared.storage.catalog.loadFailed');
    expect(saveButton?.props('disabled')).toBe(false);
    wrapper.unmount();
  });

  it('distinguishes an empty driver directory and disables write and probe', async () => {
    api.drivers.mockResolvedValue([]);
    const wrapper = await openStorage();
    expect(wrapper.text()).toContain('shared.storage.catalog.empty');
    expect(wrapper.text()).not.toContain('shared.storage.catalog.loadFailed');
    const actions = wrapper
      .findAllComponents(Button)
      .filter((component) =>
        ['shared.storage.save', 'shared.storage.testConnection'].includes(
          component.text(),
        ),
      );
    expect(actions.map((action) => action.props('disabled'))).toEqual([
      true,
      true,
    ]);
    wrapper.unmount();
  });

  it('keeps an edited draft when retrying an enabled unloaded driver', async () => {
    api.drivers.mockResolvedValueOnce([
      { name: 's3', display_name: 'S3', is_available: true },
      {
        name: 'qiniu-kodo',
        display_name: 'Qiniu Kodo',
        plugin_status: 'enabled',
        is_available: false,
      },
    ]);
    const wrapper = await openStorage();
    expect(wrapper.text()).toContain('shared.storage.pluginDriverNotLoaded');
    const bucket = wrapper.get('input[value="fixture-bucket"]');
    await bucket.setValue('edited-bucket');
    const retry = wrapper
      .findAllComponents(Button)
      .find((button) => button.text() === 'shared.storage.catalog.retry');
    if (!retry) throw new Error('Missing driver retry action');
    await retry.trigger('click');
    await flushPromises();
    expect(api.status).toHaveBeenCalledTimes(1);
    expect(wrapper.get('input[value="edited-bucket"]').element).toHaveProperty(
      'value',
      'edited-bucket',
    );
    wrapper.unmount();
  });

  it('submits only the edited values for the same driver', async () => {
    const wrapper = await openStorage();
    wrapper
      .getComponent({ name: 'StorageCredentialForm' })
      .vm.$emit('update:value', {
        ...initialCredentials,
        options: { secret_access_key: 'fictional-new-input' },
      });
    await flushPromises();
    expect(await saveStorage(wrapper)).toMatchObject({
      tenant_storage_driver: 's3',
      tenant_storage_options: { secret_access_key: 'fictional-new-input' },
    });
    wrapper.unmount();
  });

  it('reopens a saved Qiniu form and retains each credential when left blank', async () => {
    const qiniuBucket = 'fixture-qiniu-bucket';
    const downloadDomain = 'https://downloads.example.invalid';
    api.status
      .mockResolvedValueOnce({
        can_self_config: true,
        effective_driver: 'local',
        effective_mode: 'platform',
      })
      .mockResolvedValue({
        can_self_config: true,
        effective_driver: 'qiniu-kodo',
        effective_mode: 'custom',
        tenant_storage_base_url: downloadDomain,
        tenant_storage_driver: 'qiniu-kodo',
        tenant_storage_options: {
          access_key: '****',
          is_private: true,
          prefix: 'fixture-prefix',
          secret_key: '****',
        },
        tenant_storage_root_path: qiniuBucket,
      });

    const wrapper = await openStorage();
    wrapper
      .getComponent({ name: 'StorageDriverSelector' })
      .vm.$emit('update:value', 'qiniu-kodo');
    await flushPromises();
    const form = wrapper.getComponent({ name: 'StorageCredentialForm' });
    const [bucket, domain, accessKey, secretKey, prefix] =
      form.findAll('input');
    if (!bucket || !domain || !accessKey || !secretKey || !prefix) {
      throw new Error('Missing Qiniu configuration inputs');
    }
    await bucket.setValue(qiniuBucket);
    await domain.setValue(downloadDomain);
    await accessKey.setValue('fixture-access-key');
    await secretKey.setValue('fixture-secret-key');
    await prefix.setValue('fixture-prefix');
    form.getComponent(Switch).vm.$emit('update:checked', true);
    await flushPromises();

    expect(await saveStorage(wrapper)).toMatchObject({
      tenant_storage_driver: 'qiniu-kodo',
      tenant_storage_options: {
        access_key: 'fixture-access-key',
        is_private: true,
        prefix: 'fixture-prefix',
        secret_key: 'fixture-secret-key',
      },
    });

    const reopened = wrapper.getComponent({ name: 'StorageCredentialForm' });
    const [reopenedAk, reopenedSk, reopenedPrefix] = reopened
      .findAll('input')
      .slice(2);
    if (!reopenedAk || !reopenedSk || !reopenedPrefix) {
      throw new Error('Missing saved Qiniu configuration inputs');
    }
    expect(reopenedAk.element.value).toBe('');
    expect(reopenedSk.element.value).toBe('');
    expect(reopenedPrefix.element.value).toBe('fixture-prefix');
    expect(reopened.getComponent(Switch).props('checked')).toBe(true);
    expect(
      reopened.text().split('shared.storage.field.credentialConfigured'),
    ).toHaveLength(3);

    const probeButton = wrapper
      .findAllComponents(Button)
      .find((item) => item.text() === 'shared.storage.testConnection');
    if (!probeButton) throw new Error('Missing storage probe action');
    await probeButton.trigger('click');
    await flushPromises();
    expect(api.probe).toHaveBeenCalledExactlyOnceWith({
      driver: 'qiniu-kodo',
      root_path: qiniuBucket,
      base_url: downloadDomain,
      config: { is_private: true, prefix: 'fixture-prefix' },
    });

    api.save.mockClear();
    await reopenedSk.setValue('fixture-rotated-secret');
    await reopenedPrefix.setValue('');
    reopened.getComponent(Switch).vm.$emit('update:checked', false);
    expect(await saveStorage(wrapper)).toMatchObject({
      tenant_storage_options: {
        is_private: false,
        prefix: '',
        secret_key: 'fixture-rotated-secret',
      },
    });
    wrapper.unmount();
  });

  it('discards the previous driver draft and sends only the new driver values', async () => {
    const wrapper = await openStorage();
    wrapper
      .getComponent({ name: 'StorageCredentialForm' })
      .vm.$emit('update:value', {
        ...initialCredentials,
        options: { access_key_id: 'fictional-previous-draft' },
      });
    wrapper
      .getComponent({ name: 'StorageDriverSelector' })
      .vm.$emit('update:value', 'qiniu-kodo');
    await flushPromises();

    const form = wrapper.getComponent({ name: 'StorageCredentialForm' });
    expect(form.props('value')).toEqual({
      root_path: '',
      base_url: '',
      options: {},
    });
    form.vm.$emit('update:value', {
      ...initialCredentials,
      options: { secret_key: 'fictional-different-driver-input' },
    });
    await flushPromises();
    expect(await saveStorage(wrapper)).toMatchObject({
      tenant_storage_driver: 'qiniu-kodo',
      tenant_storage_options: {
        secret_key: 'fictional-different-driver-input',
      },
    });
    expect(api.save.mock.calls[0]?.[0].tenant_storage_options).toEqual({
      secret_key: 'fictional-different-driver-input',
    });
    wrapper.unmount();
  });

  it('clears a private Qiniu download domain for signed native HTTPS access', async () => {
    const qiniuBucket = 'fixture-qiniu-bucket';
    const downloadDomain = 'https://downloads.example.invalid';
    const qiniuStatus = {
      can_self_config: true,
      effective_driver: 'qiniu-kodo',
      effective_mode: 'custom',
      tenant_storage_base_url: downloadDomain,
      tenant_storage_driver: 'qiniu-kodo',
      tenant_storage_options: {
        access_key: '****',
        is_private: true,
        secret_key: '****',
      },
      tenant_storage_root_path: qiniuBucket,
    };
    api.status
      .mockClear()
      .mockResolvedValueOnce(qiniuStatus)
      .mockResolvedValue({
        ...qiniuStatus,
        tenant_storage_base_url: '',
      });

    const wrapper = await openStorage();
    const form = wrapper.getComponent({ name: 'StorageCredentialForm' });
    const domainField = form
      .findAllComponents(FormItem)
      .find((item) => item.props('label') === 'shared.storage.field.baseUrl');
    if (!domainField) throw new Error('Missing Qiniu download domain field');
    expect(domainField.props('required')).toBe(false);
    expect(domainField.text()).toContain(
      'shared.storage.field.qiniuPrivateDownloadDomainHint',
    );

    await form.getComponent(Switch).trigger('click');
    await flushPromises();
    expect(domainField.props('required')).toBe(true);
    expect(domainField.text()).toContain(
      'shared.storage.field.qiniuDownloadDomainHint',
    );
    await form.getComponent(Switch).trigger('click');
    await flushPromises();
    await domainField.get('input').setValue('');

    const probeButton = wrapper
      .findAllComponents(Button)
      .find((item) => item.text() === 'shared.storage.testConnection');
    if (!probeButton) throw new Error('Missing storage probe action');
    await probeButton.trigger('click');
    await flushPromises();
    expect(api.probe).toHaveBeenCalledExactlyOnceWith({
      driver: 'qiniu-kodo',
      root_path: qiniuBucket,
      base_url: '',
      config: { is_private: true },
    });
    expect(await saveStorage(wrapper)).toEqual({
      tenant_storage_mode: 'custom',
      tenant_storage_driver: 'qiniu-kodo',
      tenant_storage_root_path: qiniuBucket,
      tenant_storage_base_url: '',
    });
    expect(api.status).toHaveBeenCalledTimes(2);
    expect(
      wrapper.getComponent({ name: 'StorageCredentialForm' }).props('value'),
    ).toMatchObject({ base_url: '', options: { is_private: true } });
    wrapper.unmount();
  });
});
