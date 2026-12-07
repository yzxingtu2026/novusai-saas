// Test type: behavioral
import type { TenantDomainInfoRaw } from '#/types/domain';

import { describe, expect, it } from 'vitest';

import { transformDomainInfo } from '#/types/domain';

import {
  canCopyManagedPublicCertificate,
  getDomainSslPresentation,
  getManagedHttpsPresentation,
  usesManagedDomainHttps,
} from '../domain-presentation';

describe('shared domain SSL presentation', () => {
  it.each([
    ['active', 'success'],
    ['expired', 'error'],
    ['failed', 'error'],
    ['provisioning', 'processing'],
    ['pending', 'processing'],
    ['revoked', 'warning'],
    ['none', 'default'],
  ])('preserves %s as its own visible state', (status, color) => {
    expect(getDomainSslPresentation(status)).toMatchObject({
      key: status,
      color,
    });
  });

  it.each([
    ['active', 'success'],
    ['expiring', 'warning'],
    ['expired', 'error'],
    ['unconfigured', 'default'],
  ] as const)('shows actual managed HTTPS %s state', (status, color) => {
    expect(
      getManagedHttpsPresentation({
        configured: true,
        covered: true,
        status,
        expiresAt: null,
        autoRenew: false,
      }),
    ).toEqual({ key: status, color });
  });

  it('never treats a configured non-covering certificate as active', () => {
    expect(
      getManagedHttpsPresentation({
        configured: true,
        covered: false,
        status: 'unconfigured',
        expiresAt: '2027-01-10',
        autoRenew: false,
      }),
    ).toEqual({ key: 'uncovered', color: 'error' });
    expect(getManagedHttpsPresentation(null)).toEqual({
      key: 'unconfigured',
      color: 'default',
    });
  });
});

describe('shared domain API projection', () => {
  const row = {
    id: 1,
    tenant_id: 2,
    domain: 'portal.example.com',
    domain_type: 'custom',
    is_verified: false,
    is_primary: true,
    ssl_status: 'none',
    cname_target: 'suggestion.example.com',
    verification_info: {
      dns_name: '_proof.portal.example.com',
      dns_type: 'TXT',
      dns_value: 'fixture-verification-value',
    },
    created_at: '2026-12-08',
    updated_at: '2026-12-08',
  } satisfies TenantDomainInfoRaw;

  it('keeps the suggestion and server-provided TXT for normal custom domains', () => {
    const result = transformDomainInfo(row);
    expect(result.cnameTarget).toBe('suggestion.example.com');
    expect(result.verificationInfo).toMatchObject({
      host: '_proof.portal.example.com',
      type: 'TXT',
      value: 'fixture-verification-value',
    });
  });

  it('omits CNAME for defaults, explicit edge domains and a normalized self-target', () => {
    const edge = {
      issuer: null,
      issued_at: null,
      expires_at: null,
      fingerprint_sha256: null,
      checked_at: null,
      status: 'unknown',
      renewal: 'unknown',
      has_public_certificate: false,
    } as const;
    expect(
      transformDomainInfo({ ...row, domain_type: 'default' }).cnameTarget,
    ).toBeUndefined();
    expect(transformDomainInfo({ ...row, edge_https: edge })).toMatchObject({
      cnameTarget: undefined,
      edgeHttps: {
        status: 'unknown',
        renewal: 'unknown',
        hasPublicCertificate: false,
      },
    });
    expect(
      transformDomainInfo({ ...row, cname_target: 'PORTAL.EXAMPLE.COM.' })
        .cnameTarget,
    ).toBeUndefined();
  });

  it('recognizes an unverified ingress-managed domain without exposing live evidence', () => {
    const domain = transformDomainInfo({
      ...row,
      edge_https: null,
      edge_https_managed: true,
    });
    expect(domain.isVerified).toBe(false);
    expect(domain.edgeHttps).toBeNull();
    expect(domain.cnameTarget).toBeUndefined();
    expect(usesManagedDomainHttps(domain)).toBe(true);
  });

  it('uses the matching-chain availability from the ingress projection', () => {
    const domain = transformDomainInfo({
      ...row,
      domain_type: 'default',
      is_verified: true,
      managed_https: {
        configured: true,
        covered: true,
        status: 'active',
        expires_at: '2027-01-01',
        auto_renew: false,
        has_public_certificate: true,
      },
    });
    expect(domain.managedHttps?.hasPublicCertificate).toBe(true);
    expect(canCopyManagedPublicCertificate(domain)).toBe(true);
    expect(
      canCopyManagedPublicCertificate({
        ...domain,
        edgeHttps: {
          status: 'active',
          issuer: 'Ingress CA',
          issuedAt: '2026-12-08',
          expiresAt: '2027-01-01',
          checkedAt: '2026-12-08',
          fingerprintSha256: 'f'.repeat(64),
          renewal: 'unknown',
          hasPublicCertificate: false,
        },
      }),
    ).toBe(false);
  });
});
