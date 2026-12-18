// Test type: behavioral
// Exercise real drawer templates and API adapters; replace only HTTP and UI shells.
import type { VueWrapper } from '@vue/test-utils';

import type { SslCertificateInfoRaw } from '#/types/domain';

import { flushPromises, shallowMount } from '@vue/test-utils';

import { beforeEach, describe, expect, it, vi } from 'vitest';

import TenantDetailDrawer from '#/views/tenant/system-mgmt/domains/modules/DomainsDetailDrawer.vue';
import TenantSslDrawer from '#/views/tenant/system-mgmt/domains/modules/DomainsSslDrawer.vue';

import AdminDetailDrawer from '../DomainsDetailDrawer.vue';
import AdminSslDrawer from '../DomainsSslDrawer.vue';

const fixtures = vi.hoisted(() => ({
  drawer: {} as { onOpenChange: (open: boolean) => Promise<void> },
  drawerData: {} as Record<string, unknown>,
  deniedPermissions: new Set<string>(),
  transport: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  success: vi.fn(),
  error: vi.fn(),
  copy: vi.fn(),
}));

vi.mock('#/utils/request', () => ({ requestClient: fixtures.transport }));
vi.mock('#/api', async () => ({
  adminApi: await import('#/api/admin/tenant-domain'),
}));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('#/utils', () => ({
  useAccess: () => ({
    hasAccessByCodes: (codes: string[]) =>
      !codes.some((code) => fixtures.deniedPermissions.has(code)),
  }),
}));
vi.mock('#/utils/common', () => ({
  formatDate: (date: string) => date,
  copyToClipboard: fixtures.copy,
}));
vi.mock('@vben/icons', () => ({ IconifyIcon: { template: '<i />' } }));
vi.mock('@vben/common-ui', () => ({
  useVbenDrawer: (options: typeof fixtures.drawer) => {
    fixtures.drawer = options;
    return [
      { template: '<div><slot /></div>' },
      {
        getData: () => fixtures.drawerData,
        setData: (data: Record<string, unknown>) =>
          (fixtures.drawerData = data),
      },
    ];
  },
}));
vi.mock('ant-design-vue', async (importOriginal) => ({
  ...(await importOriginal<typeof import('ant-design-vue')>()),
  message: { success: fixtures.success, error: fixtures.error },
}));
vi.mock('../DomainsDnsGuideModal.vue', () => ({ default: {} }));
vi.mock(
  '#/views/tenant/system-mgmt/domains/modules/DomainsDnsGuideModal.vue',
  () => ({ default: {} }),
);

const managedHttps = {
  configured: true,
  covered: true,
  status: 'expired',
  expiresAt: '2026-09-01T00:00:00Z',
  autoRenew: false,
};
const defaultDomainRaw = {
  id: 42,
  tenant_id: 8,
  domain: 'tc0llkrpw.e2.dakkii.cn',
  domain_type: 'default',
  is_verified: true,
  is_primary: true,
  ssl_status: 'active',
  ssl_expires_at: '2030-01-01T00:00:00Z',
  created_at: '2026-01-01',
  updated_at: '2026-01-01',
  managed_https: {
    configured: true,
    covered: true,
    status: 'expired',
    expires_at: managedHttps.expiresAt,
    auto_renew: false,
  },
};
function certificate(
  status: SslCertificateInfoRaw['status'],
  certType: SslCertificateInfoRaw['cert_type'] = 'platform',
): SslCertificateInfoRaw {
  return {
    id: 51,
    domain_id: 42,
    tenant_id: 8,
    cert_type: certType,
    status,
    issuer: 'Test CA',
    serial_number: '51',
    issued_at: '2026-01-01T00:00:00Z',
    expires_at:
      status === 'expired' ? managedHttps.expiresAt : '2027-01-01T00:00:00Z',
    auto_renew: false,
    has_certificate: true,
    has_private_key: true,
    has_chain: true,
    last_renewal_attempt: null,
    renewal_error: null,
    created_at: '2026-01-01',
    updated_at: '2026-01-01',
  };
}

const mountOptions = {
  global: {
    renderStubDefaultSlot: true,
    stubs: {
      DomainCertificateMaterial: false,
      DomainManagedHttps: false,
      AAlert: false,
      AInputPassword: {
        inheritAttrs: false,
        props: ['value'],
        emits: ['update:value'],
        template:
          '<input v-bind="$attrs" type="password" :value="value" @input="$emit(\'update:value\', $event.target.value)" />',
      },
      AButton: {
        emits: ['click'],
        template: '<button @click="$emit(\'click\')"><slot /></button>',
      },
      ASwitch: {
        name: 'ASwitch',
        emits: ['change'],
        props: {
          checked: { type: Boolean, default: false },
          loading: { type: Boolean, default: false },
        },
        template:
          '<button data-switch :data-checked="checked" @click="$emit(\'change\', !checked)">toggle</button>',
      },
    },
  },
};
const materialKey = 'shared.domain.certificateMaterial';
const privateKeyDisplay = `pre[aria-label="${materialKey}.privateTitle"]`;
const publicCertificateDisplay = `pre[aria-label="${materialKey}.publicTitle"]`;
const findPrivateKey = (wrapper: VueWrapper) =>
  wrapper.find(
    'pre[aria-label="shared.domain.certificateMaterial.privateTitle"]',
  );
const findPublicCertificate = (wrapper: VueWrapper) =>
  wrapper.find(
    'pre[aria-label="shared.domain.certificateMaterial.publicTitle"]',
  );
const certificatePem = [
  '-----BEGIN CERTIFICATE-----',
  'fixture',
  '-----END CERTIFICATE-----',
  '',
].join('\n');
const fixtureKeyText = 'fictional test key text';
const managedFingerprint = 'a'.repeat(64);

function button(wrapper: VueWrapper, label: string) {
  const result = wrapper
    .findAll('button')
    .find((node) => node.text() === label);
  if (!result) throw new Error(`Missing button: ${label}`);
  return result;
}

async function submitPrivateKeyConfirmation(wrapper: VueWrapper) {
  await button(wrapper, `${materialKey}.privateView`).trigger('click');
  await wrapper.get('input[name="password"]').setValue(' fictional password ');
  await wrapper.get('form').trigger('submit');
}

const surfaces = [
  {
    name: 'admin',
    SslDrawer: AdminSslDrawer,
    DetailDrawer: AdminDetailDrawer,
    prefix: '/admin/tenants/8/domains/42',
    renewLabel: 'admin.tenant.domain.ssl.actions.renew',
    privateManagedLabel: 'privateManaged',
  },
  {
    name: 'tenant',
    SslDrawer: TenantSslDrawer,
    DetailDrawer: TenantDetailDrawer,
    prefix: '/tenant/domains/42',
    renewLabel: 'tenant.system.domain.ssl.renew',
    privateManagedLabel: 'privateManagedTenant',
  },
] as const;

beforeEach(() => {
  vi.resetAllMocks();
  fixtures.deniedPermissions.clear();
  fixtures.drawerData = {
    domainId: 42,
    tenantId: 8,
    domain: 'custom.example.com',
    domainType: 'custom',
    isVerified: true,
  };
  fixtures.transport.get.mockResolvedValue(certificate('active'));
  fixtures.transport.post.mockResolvedValue(undefined);
  fixtures.copy.mockResolvedValue(true);
});

for (const surface of surfaces) {
  describe(`${surface.name} SSL renewal contract`, () => {
    it('default detail shows managed expiry instead of the stale active DB field', async () => {
      fixtures.transport.get.mockResolvedValue(defaultDomainRaw);
      const wrapper = shallowMount(surface.DetailDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(fixtures.transport.get.mock.calls).toEqual([
        [surface.prefix, undefined],
      ]);
      expect(wrapper.text()).toContain('shared.domain.managedHttps.expired');
      expect(wrapper.text()).toContain(managedHttps.expiresAt);
      expect(wrapper.text()).toContain(
        'shared.domain.managedHttps.manualRenew',
      );
      expect(wrapper.text()).not.toContain('2030-01-01');
      expect(wrapper.text()).not.toContain(
        surface.name === 'admin'
          ? 'admin.tenant.domain.ssl.status.active'
          : 'tenant.system.domain.ssl.active',
      );
      wrapper.unmount();
    });

    it.each(['active', 'expired'] as const)(
      'current %s platform-issued certificate can renew and toggle auto renewal',
      async (status) => {
        const cert = certificate(status);
        fixtures.transport.get.mockResolvedValue(cert);
        fixtures.transport.put.mockResolvedValue({ ...cert, auto_renew: true });
        const wrapper = shallowMount(surface.SslDrawer, mountOptions);
        await fixtures.drawer.onOpenChange(true);
        await flushPromises();
        const renew = wrapper
          .findAll('button')
          .find((button) => button.text() === surface.renewLabel);
        expect(renew?.exists()).toBe(true);
        if (!renew)
          throw new Error('Expected the current certificate renewal button');
        await renew.trigger('click');
        await flushPromises();
        expect(fixtures.transport.post.mock.calls).toEqual([
          [`${surface.prefix}/ssl/renew`, {}, undefined],
        ]);
        expect(wrapper.find('[data-switch]').exists()).toBe(true);
        await wrapper.find('[data-switch]').trigger('click');
        await flushPromises();
        expect(fixtures.transport.put.mock.calls).toEqual([
          [`${surface.prefix}/ssl/auto-renew`, { auto_renew: true }, undefined],
        ]);
        expect(wrapper.find('[data-switch]').attributes('data-checked')).toBe(
          'true',
        );
        wrapper.unmount();
      },
    );

    it.each(['revoked', 'failed', 'pending'] as const)(
      '%s platform certificate exposes no renewal action or toggle',
      async (status) => {
        fixtures.transport.get.mockResolvedValue(certificate(status));
        const wrapper = shallowMount(surface.SslDrawer, mountOptions);
        await fixtures.drawer.onOpenChange(true);
        await flushPromises();
        expect(
          wrapper.findAll('button').map((button) => button.text()),
        ).not.toContain(surface.renewLabel);
        expect(wrapper.find('[data-switch]').exists()).toBe(false);
        expect(fixtures.transport.post.mock.calls).toEqual([]);
        expect(fixtures.transport.put.mock.calls).toEqual([]);
        wrapper.unmount();
      },
    );

    it('renewal permissions hide both controls without changing read access', async () => {
      fixtures.deniedPermissions.add('tenant_domain:ssl_renew');
      fixtures.deniedPermissions.add('tenant_domain:ssl_auto_renew');
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(wrapper.text()).toContain('Test CA');
      expect(wrapper.text()).toContain(
        'shared.domain.certificateRenewal.disabled',
      );
      expect(
        wrapper.findAll('button').map((button) => button.text()),
      ).not.toContain(surface.renewLabel);
      expect(wrapper.find('[data-switch]').exists()).toBe(false);
      expect(fixtures.transport.post.mock.calls).toEqual([]);
      expect(fixtures.transport.put.mock.calls).toEqual([]);
      wrapper.unmount();
    });

    it('uploaded certificates never expose application renewal controls', async () => {
      fixtures.transport.get.mockResolvedValue(certificate('active', 'custom'));
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(
        wrapper.findAll('button').map((button) => button.text()),
      ).not.toContain(surface.renewLabel);
      expect(wrapper.find('[data-switch]').exists()).toBe(false);
      expect(wrapper.text()).toContain(
        'shared.domain.certificateRenewal.manual',
      );
      expect(wrapper.text()).not.toContain(
        'shared.domain.certificateRenewal.provision',
      );
      wrapper.unmount();
    });

    it('default shared HTTPS never loads or modifies a per-domain certificate', async () => {
      fixtures.drawerData = {
        ...fixtures.drawerData,
        domainType: 'default',
        managedHttps,
      };
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(wrapper.text()).toContain('shared.domain.managedHttps.expired');
      expect(wrapper.text()).toContain(
        'shared.domain.edgeHttps.renewalUnknown',
      );
      expect(wrapper.text()).toContain(
        'shared.domain.managedHttps.manualRenew',
      );
      expect(wrapper.findAll('button').map((button) => button.text())).toEqual(
        [],
      );
      expect(fixtures.transport.get.mock.calls).toEqual([]);
      expect(fixtures.transport.post.mock.calls).toEqual([]);
      expect(fixtures.transport.put.mock.calls).toEqual([]);
      wrapper.unmount();
    });

    it('queues first issuance with automatic renewal and shows the queued state', async () => {
      fixtures.transport.get.mockResolvedValue(null);
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();

      const issue = wrapper
        .findAll('button')
        .find(
          (button) =>
            button.text() === 'shared.domain.certificateRenewal.provision',
        );
      if (!issue) throw new Error('Missing automatic issuance action');
      await issue.trigger('click');
      await flushPromises();

      expect(fixtures.transport.post.mock.calls).toEqual([
        [
          `${surface.prefix}/ssl/provision`,
          {},
          { params: { require_auto_renew: true } },
        ],
      ]);
      expect(wrapper.text()).toContain(
        'shared.domain.certificateRenewal.provisioning',
      );
      expect(wrapper.text()).not.toContain(
        'shared.domain.certificateRenewal.provisionRequested',
      );
      expect(fixtures.success.mock.calls).toEqual([
        ['shared.domain.certificateRenewal.provisionRequested'],
      ]);
      wrapper.unmount();
    });

    it('opening an exact edge hostname displays live metadata without querying app SSL', async () => {
      fixtures.transport.get.mockResolvedValueOnce({
        certificate: certificatePem,
      });
      fixtures.drawerData = {
        ...fixtures.drawerData,
        domainType: 'custom',
        edgeHttpsManaged: true,
        edgeHttps: {
          status: 'expiring',
          issuer: 'Ingress CA',
          issuedAt: '2026-12-01T00:00:00Z',
          expiresAt: '2026-12-25T00:00:00Z',
          checkedAt: '2026-12-08T10:00:00Z',
          fingerprintSha256: 'f'.repeat(64),
          dnsNames: ['edge.example.com'],
          renewal: 'scheduled',
          hasPublicCertificate: true,
        },
      };
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(wrapper.text()).toContain('Ingress CA');
      expect(wrapper.text()).toContain('2026-12-08T10:00:00Z');
      expect(wrapper.text()).toContain(
        'shared.domain.edgeHttps.renewalScheduled',
      );
      expect(wrapper.text()).toContain('f'.repeat(64));
      expect(wrapper.text()).toContain('edge.example.com');
      expect(wrapper.text()).toContain(
        `${materialKey}.${surface.privateManagedLabel}`,
      );
      expect(wrapper.findAll('button').map((button) => button.text())).toEqual([
        'shared.domain.copyCertificate',
      ]);
      expect(wrapper.get(publicCertificateDisplay).element.textContent).toBe(
        certificatePem,
      );
      expect(fixtures.transport.get.mock.calls).toEqual([
        [
          `${surface.prefix}/ssl/public-certificate`,
          { showCodeMessage: false, showErrorMessage: false },
        ],
      ]);
      wrapper.unmount();
    });

    it('an unverified ingress-managed host shows unknown status without certificate access', async () => {
      fixtures.drawerData = {
        ...fixtures.drawerData,
        edgeHttpsManaged: true,
        edgeHttps: null,
        isVerified: false,
      };
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();

      expect(wrapper.text()).toContain('shared.domain.edgeHttps.unknown');
      expect(wrapper.findAll('button').map((button) => button.text())).toEqual(
        [],
      );
      expect(fixtures.transport.get.mock.calls).toEqual([]);
      wrapper.unmount();
    });

    it('the domain details prefer public edge evidence over stored certificate metadata', async () => {
      fixtures.transport.get.mockResolvedValue({
        ...defaultDomainRaw,
        domain_type: 'custom',
        domain: 'edge.example.com',
        ssl_status: 'failed',
        cname_target: 'edge.example.com',
        edge_https: {
          status: 'active',
          issuer: 'Ingress CA',
          issued_at: '2026-12-01T00:00:00Z',
          expires_at: '2027-02-25T00:00:00Z',
          checked_at: '2026-12-08T10:00:00Z',
          fingerprint_sha256: 'f'.repeat(64),
          renewal: 'scheduled',
          has_public_certificate: true,
        },
      });
      const wrapper = shallowMount(surface.DetailDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(wrapper.text()).toContain('Ingress CA');
      expect(wrapper.text()).toContain('2027-02-25T00:00:00Z');
      expect(wrapper.text()).not.toContain('2030-01-01');
      expect(wrapper.text()).toContain(
        'shared.domain.edgeHttps.renewalScheduled',
      );
      wrapper.unmount();
    });

    it('loads public PEM once on open and copies it without a second request', async () => {
      fixtures.transport.get
        .mockResolvedValueOnce(certificate('active'))
        .mockResolvedValueOnce({ certificate: certificatePem });
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      expect(fixtures.transport.get.mock.calls).toEqual([]);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(fixtures.transport.get.mock.calls).toEqual([
        [`${surface.prefix}/ssl`, undefined],
        [
          `${surface.prefix}/ssl/public-certificate`,
          { showCodeMessage: false, showErrorMessage: false },
        ],
      ]);
      expect(wrapper.get(publicCertificateDisplay).element.textContent).toBe(
        certificatePem,
      );
      expect(fixtures.transport.post.mock.calls).toEqual([]);
      expect(fixtures.copy.mock.calls).toEqual([]);
      const copyButton = button(wrapper, 'shared.domain.copyCertificate');

      await copyButton.trigger('click');
      await flushPromises();
      expect(fixtures.transport.get).toHaveBeenCalledTimes(2);
      expect(fixtures.copy.mock.calls).toEqual([[certificatePem]]);
      expect(fixtures.success.mock.calls).toEqual([
        ['shared.domain.copyCertificateSuccess'],
      ]);

      fixtures.copy.mockResolvedValueOnce(false);
      await copyButton.trigger('click');
      await flushPromises();
      expect(fixtures.error.mock.calls).toEqual([
        ['shared.domain.copyCertificateFailed'],
      ]);
      wrapper.unmount();
    });

    it('drops public PEM that returns after the drawer is closed', async () => {
      let complete: (value: { certificate: string }) => void = () => {};
      const pending = new Promise<{ certificate: string }>((resolve) => {
        complete = resolve;
      });
      fixtures.transport.get
        .mockResolvedValueOnce(certificate('active'))
        .mockReturnValueOnce(pending);
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(wrapper.text()).toContain(`${materialKey}.publicLoading`);
      await fixtures.drawer.onOpenChange(false);
      complete({ certificate: certificatePem });
      await flushPromises();

      expect(findPublicCertificate(wrapper).exists()).toBe(false);
      expect(fixtures.copy.mock.calls).toEqual([]);
      expect(fixtures.success.mock.calls).toEqual([]);
      expect(fixtures.error.mock.calls).toEqual([]);
      wrapper.unmount();
    });

    it('excludes historical certificates from the copy action', async () => {
      fixtures.transport.get.mockResolvedValue(certificate('revoked'));
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(wrapper.text()).not.toContain('shared.domain.copyCertificate');
      expect(fixtures.transport.get.mock.calls).toEqual([
        [`${surface.prefix}/ssl`, undefined],
      ]);
      wrapper.unmount();
    });

    it('does not read certificate material without SSL detail permission', async () => {
      fixtures.deniedPermissions.add('tenant_domain:ssl_detail');
      fixtures.drawerData = {
        ...fixtures.drawerData,
        domainType: 'default',
        managedHttps: { ...managedHttps, hasPublicCertificate: true },
      };
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(wrapper.text()).toContain(
        `${materialKey}.${surface.privateManagedLabel}`,
      );
      expect(wrapper.text()).not.toContain('shared.domain.copyCertificate');
      expect(fixtures.transport.get.mock.calls).toEqual([]);
      expect(fixtures.transport.post.mock.calls).toEqual([]);
      wrapper.unmount();
    });

    it('keeps public PEM readable when private export permission is absent', async () => {
      fixtures.deniedPermissions.add('tenant_domain:ssl_export_private_key');
      fixtures.transport.get
        .mockResolvedValueOnce({
          ...certificate('active'),
          can_export_private_key: true,
        })
        .mockResolvedValueOnce({ certificate: certificatePem });
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(wrapper.get(publicCertificateDisplay).element.textContent).toBe(
        certificatePem,
      );
      expect(wrapper.text()).not.toContain(`${materialKey}.privateView`);
      expect(fixtures.transport.post.mock.calls).toEqual([]);
      wrapper.unmount();
    });

    it('allows an explicit retry after the initial public PEM read fails', async () => {
      fixtures.transport.get
        .mockResolvedValueOnce(certificate('active'))
        .mockRejectedValueOnce(new Error('Network unavailable'));
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(findPublicCertificate(wrapper).exists()).toBe(false);
      expect(wrapper.text()).toContain(`${materialKey}.publicLoadFailed`);
      expect(wrapper.text()).toContain(`${materialKey}.privateUnavailable`);
      expect(wrapper.text()).not.toContain(`${materialKey}.privateView`);

      fixtures.transport.get.mockResolvedValueOnce({
        certificate: certificatePem,
      });
      await button(wrapper, 'shared.domain.retry').trigger('click');
      await flushPromises();
      expect(wrapper.get(publicCertificateDisplay).element.textContent).toBe(
        certificatePem,
      );
      expect(fixtures.transport.get.mock.calls[2]?.[0]).toBe(
        `${surface.prefix}/ssl/public-certificate`,
      );
      expect(fixtures.transport.post.mock.calls).toEqual([]);
      expect(fixtures.copy.mock.calls).toEqual([]);
      wrapper.unmount();
    });

    it('requires fresh password confirmation and hides the accepted key after copying', async () => {
      fixtures.transport.get.mockResolvedValue({
        ...certificate('active'),
        can_export_private_key: true,
        dns_names: ['custom.example.com'],
      });
      fixtures.transport.post.mockResolvedValue({
        private_key: fixtureKeyText,
      });
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(wrapper.text()).toContain('custom.example.com');
      expect(fixtures.transport.post.mock.calls).toEqual([]);

      await submitPrivateKeyConfirmation(wrapper);
      await flushPromises();
      expect(fixtures.transport.post).toHaveBeenCalledExactlyOnceWith(
        `${surface.prefix}/ssl/private-key`,
        { certificate_id: 51, password: ' fictional password ' },
        {
          cancelDuplicateRequest: false,
          showCodeMessage: false,
          showErrorMessage: false,
          signal: expect.any(AbortSignal),
          skipAuthRecovery: true,
        },
      );
      expect(wrapper.find('input[name="password"]').exists()).toBe(false);
      expect(wrapper.get(privateKeyDisplay).text()).toBe(fixtureKeyText);
      expect(fixtures.copy.mock.calls).toEqual([]);

      await button(wrapper, `${materialKey}.privateCopy`).trigger('click');
      await flushPromises();
      expect(fixtures.copy.mock.calls).toEqual([[fixtureKeyText]]);
      expect(findPrivateKey(wrapper).exists()).toBe(false);
      expect(wrapper.text()).toContain(`${materialKey}.privateView`);
      await submitPrivateKeyConfirmation(wrapper);
      await flushPromises();
      expect(wrapper.get(privateKeyDisplay).text()).toBe(fixtureKeyText);
      await button(wrapper, `${materialKey}.privateHide`).trigger('click');
      expect(findPrivateKey(wrapper).exists()).toBe(false);
      wrapper.unmount();
    });

    it('clears the private key when the page is hidden or the display timer ends', async () => {
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      fixtures.transport.get.mockResolvedValue({
        ...certificate('active'),
        can_export_private_key: true,
      });
      fixtures.transport.post.mockResolvedValue({
        private_key: fixtureKeyText,
      });
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      try {
        vi.useFakeTimers({ toFake: ['clearTimeout', 'setTimeout'] });
        await submitPrivateKeyConfirmation(wrapper);
        await Promise.resolve();
        expect(wrapper.text()).toContain(fixtureKeyText);
        await vi.advanceTimersByTimeAsync(30_000);
        expect(wrapper.text()).not.toContain(fixtureKeyText);

        await submitPrivateKeyConfirmation(wrapper);
        await Promise.resolve();
        expect(wrapper.text()).toContain(fixtureKeyText);
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
        document.dispatchEvent(new Event('visibilitychange'));
        await wrapper.vm.$nextTick();
        expect(wrapper.text()).not.toContain(fixtureKeyText);
        expect(fixtures.copy.mock.calls).toEqual([]);
      } finally {
        vi.restoreAllMocks();
        vi.useRealTimers();
        wrapper.unmount();
      }
    });

    it('aborts the private request on close and suppresses its response after reopen', async () => {
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      fixtures.transport.get.mockResolvedValue({
        ...certificate('active'),
        can_export_private_key: true,
      });
      let complete: (value: { private_key: string }) => void = () => {};
      fixtures.transport.post.mockReturnValueOnce(
        new Promise<{ private_key: string }>((resolve) => {
          complete = resolve;
        }),
      );
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      await submitPrivateKeyConfirmation(wrapper);
      const requestSignal = fixtures.transport.post.mock.calls[0]?.[2]?.signal;
      expect(requestSignal?.aborted).toBe(false);

      await fixtures.drawer.onOpenChange(false);
      fixtures.drawerData = { ...fixtures.drawerData, domainId: 43 };
      fixtures.transport.get.mockResolvedValue({
        ...certificate('active'),
        id: 52,
        domain_id: 43,
        can_export_private_key: true,
      });
      await fixtures.drawer.onOpenChange(true);
      complete({ private_key: fixtureKeyText });
      await flushPromises();
      expect(requestSignal?.aborted).toBe(true);
      expect(wrapper.text()).not.toContain(fixtureKeyText);
      expect(wrapper.text()).toContain(`${materialKey}.privateView`);
      expect(fixtures.copy.mock.calls).toEqual([]);
      wrapper.unmount();
    });

    it('clears revealed certificate material when retargeting an open drawer', async () => {
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      fixtures.transport.get.mockResolvedValue({
        ...certificate('active'),
        can_export_private_key: true,
      });
      fixtures.transport.post.mockResolvedValue({
        private_key: fixtureKeyText,
      });
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      await submitPrivateKeyConfirmation(wrapper);
      await flushPromises();
      expect(wrapper.get(privateKeyDisplay).text()).toBe(fixtureKeyText);
      fixtures.transport.get.mockResolvedValue({
        ...certificate('active'),
        id: 52,
        domain_id: 43,
        can_export_private_key: false,
      });

      wrapper.vm.open({
        domain: 'another.example.com',
        domainId: 43,
        domainType: 'custom',
        isVerified: true,
        sslStatus: 'active',
        tenantId: 8,
      });
      await flushPromises();
      expect(findPrivateKey(wrapper).exists()).toBe(false);
      expect(wrapper.text()).not.toContain(`${materialKey}.privateView`);
      expect(
        fixtures.transport.get.mock.calls.map(([route]) => route),
      ).toContain(
        surface.name === 'admin'
          ? '/admin/tenants/8/domains/43/ssl'
          : '/tenant/domains/43/ssl',
      );
      wrapper.unmount();
    });

    it('current certificate explains publication is unconfirmed and gives release/check steps', async () => {
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      expect(wrapper.text()).toContain('shared.domain.publicationUnconfirmed');
      expect(wrapper.text()).toContain('shared.domain.publicationInstallStep');
      expect(wrapper.text()).toContain('shared.domain.publicationVerifyStep');
      wrapper.unmount();
    });

    it('a rejected toggle keeps the prior preference and emits no success', async () => {
      fixtures.transport.put.mockRejectedValueOnce(
        new Error('Rejected by server'),
      );
      const wrapper = shallowMount(surface.SslDrawer, mountOptions);
      await fixtures.drawer.onOpenChange(true);
      await flushPromises();
      await wrapper.find('[data-switch]').trigger('click');
      await flushPromises();
      expect(wrapper.find('[data-switch]').attributes('data-checked')).toBe(
        'false',
      );
      expect(fixtures.success.mock.calls).toEqual([]);
      wrapper.unmount();
    });
  });
}

describe('ingress-managed private key access', () => {
  const defaultDrawerData = {
    domain: 'tenant.ingress.example.com',
    domainId: 42,
    domainType: 'default',
    isVerified: true,
    managedHttps: {
      ...managedHttps,
      hasPublicCertificate: true,
      status: 'active',
    },
    sslStatus: 'active',
    tenantId: 8,
  } as const;
  const options = {
    cancelDuplicateRequest: false,
    showCodeMessage: false,
    showErrorMessage: false,
    signal: expect.any(AbortSignal),
    skipAuthRecovery: true,
  };

  it('requests the authorized platform key by current leaf fingerprint after confirming the password', async () => {
    fixtures.drawerData = defaultDrawerData;
    fixtures.transport.get.mockResolvedValueOnce({
      certificate: certificatePem,
      managed_private_key_fingerprint: managedFingerprint,
    });
    fixtures.transport.post.mockResolvedValueOnce({
      private_key: fixtureKeyText,
    });
    const wrapper = shallowMount(AdminSslDrawer, mountOptions);
    await fixtures.drawer.onOpenChange(true);
    await flushPromises();

    expect(fixtures.transport.get.mock.calls).toEqual([
      [
        '/admin/tenants/8/domains/42/ssl/public-certificate',
        { showCodeMessage: false, showErrorMessage: false },
      ],
    ]);
    expect(fixtures.transport.post.mock.calls).toEqual([]);
    expect(findPrivateKey(wrapper).exists()).toBe(false);
    await submitPrivateKeyConfirmation(wrapper);
    await flushPromises();
    expect(fixtures.transport.post).toHaveBeenCalledExactlyOnceWith(
      '/admin/tenants/8/domains/42/ssl/private-key',
      {
        fingerprint_sha256: managedFingerprint,
        password: ' fictional password ',
      },
      options,
    );
    expect(wrapper.get(privateKeyDisplay).text()).toBe(fixtureKeyText);
    await button(wrapper, `${materialKey}.privateCopy`).trigger('click');
    await flushPromises();
    expect(fixtures.copy.mock.calls).toEqual([[fixtureKeyText]]);
    expect(findPrivateKey(wrapper).exists()).toBe(false);
    expect(wrapper.get(publicCertificateDisplay).element.textContent).toBe(
      certificatePem,
    );
    wrapper.unmount();
  });

  it('leaves tenant-side ingress keys unavailable even if a public response contains a fingerprint', async () => {
    fixtures.drawerData = defaultDrawerData;
    fixtures.transport.get.mockResolvedValueOnce({
      certificate: certificatePem,
      managed_private_key_fingerprint: managedFingerprint,
    });
    const wrapper = shallowMount(TenantSslDrawer, mountOptions);
    await fixtures.drawer.onOpenChange(true);
    await flushPromises();

    expect(wrapper.get(publicCertificateDisplay).element.textContent).toBe(
      certificatePem,
    );
    expect(wrapper.text()).toContain(`${materialKey}.privateManagedTenant`);
    expect(wrapper.text()).not.toContain(`${materialKey}.privateView`);
    expect(fixtures.transport.post.mock.calls).toEqual([]);
    wrapper.unmount();
  });

  it('aborts a stale fingerprint request and discards its response after retargeting', async () => {
    const nextFingerprint = 'b'.repeat(64);
    let resolveOld!: (result: { private_key: string }) => void;
    fixtures.drawerData = defaultDrawerData;
    fixtures.transport.get
      .mockResolvedValueOnce({
        certificate: certificatePem,
        managed_private_key_fingerprint: managedFingerprint,
      })
      .mockResolvedValueOnce({
        certificate: certificatePem,
        managed_private_key_fingerprint: nextFingerprint,
      });
    fixtures.transport.post
      .mockReturnValueOnce(
        new Promise<{ private_key: string }>((resolve) => {
          resolveOld = resolve;
        }),
      )
      .mockResolvedValueOnce({ private_key: 'new fictional test key text' });
    const wrapper = shallowMount(AdminSslDrawer, mountOptions);
    await fixtures.drawer.onOpenChange(true);
    await flushPromises();
    await submitPrivateKeyConfirmation(wrapper);
    const oldSignal = fixtures.transport.post.mock.calls[0]?.[2]?.signal;
    expect(oldSignal?.aborted).toBe(false);

    wrapper.vm.open({
      ...defaultDrawerData,
      domain: 'other.ingress.example.com',
      domainId: 43,
    });
    await flushPromises();
    expect(oldSignal?.aborted).toBe(true);
    await submitPrivateKeyConfirmation(wrapper);
    await flushPromises();
    expect(fixtures.transport.post.mock.calls).toEqual([
      [
        '/admin/tenants/8/domains/42/ssl/private-key',
        {
          fingerprint_sha256: managedFingerprint,
          password: ' fictional password ',
        },
        options,
      ],
      [
        '/admin/tenants/8/domains/43/ssl/private-key',
        {
          fingerprint_sha256: nextFingerprint,
          password: ' fictional password ',
        },
        options,
      ],
    ]);
    resolveOld({ private_key: 'obsolete fictional key text' });
    await flushPromises();
    expect(wrapper.get(privateKeyDisplay).text()).toBe(
      'new fictional test key text',
    );
    expect(wrapper.text()).not.toContain('obsolete fictional key text');
    expect(fixtures.copy.mock.calls).toEqual([]);
    wrapper.unmount();
  });
});
