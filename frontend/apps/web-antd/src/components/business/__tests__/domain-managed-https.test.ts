// Test type: behavioral
import type { EdgeHttpsInfo, ManagedHttpsInfo } from '#/types/domain';

import { shallowMount } from '@vue/test-utils';

import { describe, expect, it, vi } from 'vitest';

import DomainManagedHttps from '../domain-managed-https.vue';

vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('#/utils/common', () => ({ formatDate: (date: string) => date }));

describe('deployment-managed HTTPS summary', () => {
  it('labels legacy deployment metadata separately from unconfirmed live status', () => {
    const wrapper = shallowMount(DomainManagedHttps, {
      props: {
        detail: true,
        info: {
          configured: true,
          covered: true,
          status: 'expiring',
          expiresAt: '2026-10-30T00:00:00Z',
          autoRenew: false,
        },
      },
      global: { renderStubDefaultSlot: true },
    });
    expect(wrapper.text()).toContain('shared.domain.managedHttps.expiring');
    expect(wrapper.text()).toContain('2026-10-30T00:00:00Z');
    expect(wrapper.text()).toContain('shared.domain.edgeHttps.legacyPem');
    expect(wrapper.text()).toContain('shared.domain.edgeHttps.renewalUnknown');
    expect(wrapper.text()).toContain('shared.domain.edgeHttps.unknown');
    expect(wrapper.text()).toContain('shared.domain.managedHttps.manualRenew');
  });

  it.each(['unknown', 'expired'] as const)(
    'shows an enabled deployment setting while public certificate status is %s and its schedule is unverified',
    (status) => {
      const wrapper = shallowMount(DomainManagedHttps, {
        props: {
          info: {
            configured: true,
            covered: true,
            status: 'active',
            expiresAt: null,
            autoRenew: true,
          },
          edge: { status, renewal: 'unknown' } as EdgeHttpsInfo,
        },
      });
      expect(wrapper.text()).toContain('shared.domain.managedHttps.autoRenew');
      expect(wrapper.text()).toContain(
        'shared.domain.edgeHttps.renewalUnknown',
      );
      expect(wrapper.text()).not.toContain(
        'shared.domain.edgeHttps.renewalScheduled',
      );
    },
  );

  it.each([
    { configured: false, covered: true, status: 'active', autoRenew: true },
    { configured: true, covered: false, status: 'active', autoRenew: true },
    {
      configured: true,
      covered: true,
      status: 'unconfigured',
      autoRenew: true,
    },
    { configured: true, covered: true, status: 'active' },
    { configured: true, covered: true, autoRenew: true },
    {
      configured: true,
      covered: true,
      status: 'active',
      autoRenew: 'true',
    },
  ])('does not infer a deployment setting from incomplete info %#', (info) => {
    const wrapper = shallowMount(DomainManagedHttps, {
      props: {
        info: { ...info, expiresAt: null } as ManagedHttpsInfo,
      },
    });
    expect(wrapper.text()).toContain('shared.domain.edgeHttps.renewalUnknown');
    expect(wrapper.text()).not.toContain(
      'shared.domain.managedHttps.autoRenew',
    );
    expect(wrapper.text()).not.toContain(
      'shared.domain.managedHttps.manualRenew',
    );
  });

  it.each([true, false])(
    'prefers a confirmed public schedule over deployment setting %s',
    (autoRenew) => {
      const wrapper = shallowMount(DomainManagedHttps, {
        props: {
          info: {
            configured: true,
            covered: true,
            status: 'active',
            expiresAt: null,
            autoRenew,
          },
          edge: { status: 'active', renewal: 'scheduled' } as EdgeHttpsInfo,
        },
      });
      expect(wrapper.text()).toContain(
        'shared.domain.edgeHttps.renewalScheduled',
      );
      expect(wrapper.text()).not.toContain(
        'shared.domain.edgeHttps.renewalUnknown',
      );
      expect(wrapper.text()).not.toContain(
        'shared.domain.managedHttps.autoRenew',
      );
      expect(wrapper.text()).not.toContain(
        'shared.domain.managedHttps.manualRenew',
      );
    },
  );

  it('shows unavailable evidence without fabricating certificate validity or renewal', () => {
    const wrapper = shallowMount(DomainManagedHttps, {
      props: { detail: true, info: null },
      global: { renderStubDefaultSlot: true },
    });
    expect(wrapper.text()).toContain('shared.domain.edgeHttps.unknown');
    expect(wrapper.text()).toContain('shared.domain.edgeHttps.renewalUnknown');
    expect(wrapper.text()).not.toContain('shared.domain.managedHttps.active');
    expect(wrapper.text()).not.toContain('shared.domain.edgeHttps.expiresAt');
    expect(wrapper.text()).not.toContain(
      'shared.domain.managedHttps.autoRenew',
    );
  });
  it('shows the public certificate evidence and verified schedule in the compact view', () => {
    const wrapper = shallowMount(DomainManagedHttps, {
      props: {
        edge: {
          status: 'active',
          issuer: 'Example CA',
          issuedAt: '2026-11-25T00:00:00Z',
          expiresAt: '2027-02-25T00:00:00Z',
          checkedAt: '2026-12-08T10:00:00Z',
          fingerprintSha256: 'a'.repeat(64),
          renewal: 'scheduled',
        },
      },
      global: { renderStubDefaultSlot: true },
    });
    expect(wrapper.text()).toContain('shared.domain.edgeHttps.active');
    expect(wrapper.text()).toContain('Example CA');
    expect(wrapper.text()).toContain('2027-02-25T00:00:00Z');
    expect(wrapper.text()).toContain('2026-12-08T10:00:00Z');
    expect(wrapper.text()).toContain(
      'shared.domain.edgeHttps.renewalScheduled',
    );
    expect(wrapper.text()).not.toContain('shared.domain.edgeHttps.fingerprint');
  });
});
