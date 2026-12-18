export function normalizeDomainHostname(value: string): string {
  const hostname = value.trim().toLowerCase().replace(/\.$/, '');
  if (hostname.includes(':')) {
    try {
      const address = hostname.startsWith('[') ? hostname : `[${hostname}]`;
      return new URL(`http://${address}`).hostname;
    } catch {
      return '';
    }
  }
  return hostname.length <= 253 &&
    hostname
      .split('.')
      .every((label) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))
    ? hostname
    : '';
}

export function isCustomDomain(value: string): boolean {
  const hostname = normalizeDomainHostname(value);
  return Boolean(
    hostname && hostname.includes('.') && !/^[\d.]+$/.test(hostname),
  );
}

export function isUnknownTenantDomainError(error: unknown): boolean {
  const candidate = error as null | {
    code?: number | string;
    response?: { data?: { code?: number }; status?: number };
  };
  return (
    candidate?.code === 4040 ||
    candidate?.response?.data?.code === 4040 ||
    candidate?.response?.status === 404
  );
}

/** Return whether a public configuration failure is likely temporary. */
export function isTransientPublicConfigError(error: unknown): boolean {
  const candidate = error as null | {
    code?: number;
    response?: { data?: { code?: number }; status?: number };
    message?: string;
  };
  const status = candidate?.response?.status;
  if (typeof status === 'number') {
    return status === 408 || status === 429 || status >= 500;
  }

  const responseCode = candidate?.response?.data?.code;
  if (typeof responseCode === 'number') {
    return responseCode !== 4040 && responseCode >= 500;
  }

  if (typeof candidate?.code === 'number') {
    return candidate.code !== 4040 && candidate.code >= 500;
  }

  if (
    typeof candidate?.code === 'string' &&
    /ERR_NETWORK|ERR_BAD_RESPONSE|ECONN|ETIMEDOUT|ENOTFOUND/i.test(
      candidate.code,
    )
  ) {
    return true;
  }

  if (typeof candidate?.message === 'string') {
    if (/captcha plugin|configured .* unavailable/i.test(candidate.message)) {
      return false;
    }
    return /temporary|network|timeout|outage|unavailable|failed to fetch/i.test(
      candidate.message,
    );
  }

  return false;
}

export function isDomainEntryUnavailable(
  isDomainDetected: boolean,
  isDomainTenantDomain: boolean | null,
): boolean {
  return !isDomainDetected || isDomainTenantDomain === null;
}

export function shouldRequestTenantPublicConfig(
  isDomainDetected: boolean,
  isDomainTenantDomain: boolean | null,
): boolean {
  return isDomainDetected && isDomainTenantDomain === true;
}

/** Exact host matches only. Neither DNS nor a tenant suffix proves ownership. */
export function isPlatformHostname(
  hostname: string,
  domains?: string[],
): boolean {
  const runtimeDomains =
    import.meta.env.PROD && typeof window !== 'undefined'
      ? window._VBEN_ADMIN_PRO_APP_CONF_?.VITE_PLATFORM_DOMAINS
      : undefined;
  const configured =
    runtimeDomains ?? import.meta.env.VITE_PLATFORM_DOMAINS ?? '';
  const candidates = domains ?? configured.split(',');
  return Boolean(
    hostname &&
    candidates.some(
      (domain: string) => normalizeDomainHostname(domain) === hostname,
    ),
  );
}
