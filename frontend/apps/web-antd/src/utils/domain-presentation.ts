import type {
  EdgeHttpsInfo,
  ManagedHttpsInfo,
  SslCertificateInfo,
  SslCertStatus,
  SslStatus,
  TenantDomainInfo,
} from '#/types/domain';

export function usesManagedDomainHttps(
  domain: Pick<
    TenantDomainInfo,
    'domainType' | 'edgeHttps' | 'edgeHttpsManaged'
  >,
): boolean {
  return (
    domain.domainType === 'default' ||
    Boolean(domain.edgeHttpsManaged || domain.edgeHttps)
  );
}

export function canCopyManagedPublicCertificate(
  domain: Pick<TenantDomainInfo, 'domainType' | 'edgeHttps' | 'managedHttps'>,
): boolean {
  const edgeCopyAvailable = domain.edgeHttps?.hasPublicCertificate;
  if (edgeCopyAvailable !== undefined) return edgeCopyAvailable;
  if (domain.domainType !== 'default' || domain.edgeHttps?.fingerprintSha256)
    return false;
  const certificate = domain.managedHttps;
  return (
    certificate?.hasPublicCertificate ??
    Boolean(
      certificate?.configured &&
      certificate.covered &&
      (certificate.status === 'active' || certificate.status === 'expiring'),
    )
  );
}

export function isCurrentCertificate(
  cert?: null | Pick<SslCertificateInfo, 'status'>,
): boolean {
  return cert?.status === 'active' || cert?.status === 'expired';
}

/** The detail API selects the current record; renewal manages active/expired platform certificates. */
export function supportsCertificateRenewal(
  cert?: null | Pick<SslCertificateInfo, 'certType' | 'status'>,
): boolean {
  return cert?.certType === 'platform' && isCurrentCertificate(cert);
}

const SSL_PRESENTATION = {
  active: { color: 'success', icon: 'lucide:shield-check', status: 'success' },
  expired: { color: 'error', icon: 'lucide:shield-off', status: 'error' },
  failed: { color: 'error', icon: 'lucide:shield-x', status: 'error' },
  none: { color: 'default', icon: 'lucide:shield-x', status: 'default' },
  pending: { color: 'processing', icon: 'lucide:shield', status: 'processing' },
  provisioning: {
    color: 'processing',
    icon: 'lucide:shield',
    status: 'processing',
  },
  revoked: { color: 'warning', icon: 'lucide:shield-off', status: 'warning' },
} as const;

export function getDomainSslPresentation(
  status: SslCertStatus | SslStatus | string | undefined,
) {
  const key =
    status && Object.hasOwn(SSL_PRESENTATION, status)
      ? (status as keyof typeof SSL_PRESENTATION)
      : 'none';
  return { ...SSL_PRESENTATION[key], key };
}

export function getManagedHttpsPresentation(info?: ManagedHttpsInfo | null) {
  if (!info?.configured) {
    return { color: 'default', key: 'unconfigured' } as const;
  }
  if (!info.covered) return { color: 'error', key: 'uncovered' } as const;
  if (info.status === 'unconfigured')
    return { color: 'default', key: 'unconfigured' } as const;
  if (info.status === 'expired')
    return { color: 'error', key: 'expired' } as const;
  if (info.status === 'expiring')
    return { color: 'warning', key: 'expiring' } as const;
  return { color: 'success', key: 'active' } as const;
}

const EDGE_HTTPS_COLORS = {
  active: 'success',
  expired: 'error',
  expiring: 'warning',
  unknown: 'default',
} as const;

export function getEdgeHttpsPresentation(info?: EdgeHttpsInfo | null) {
  const key = info?.status ?? 'unknown';
  return { color: EDGE_HTTPS_COLORS[key], key };
}
