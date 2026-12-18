import { describe, expect, it } from 'vitest';

import {
  isTransientPublicConfigError,
  maintenanceReturnPath,
} from '../utils/public-config-domain';

describe('public config recovery', () => {
  it('only treats temporary HTTP and transport problems as maintenance', () => {
    expect(isTransientPublicConfigError({ response: { status: 503 } })).toBe(
      true,
    );
    expect(isTransientPublicConfigError({ code: 'ERR_NETWORK' })).toBe(true);
    expect(isTransientPublicConfigError({ response: { status: 404 } })).toBe(
      false,
    );
    expect(isTransientPublicConfigError({ code: 503 })).toBe(false);
    expect(isTransientPublicConfigError({ code: 4040 })).toBe(false);
    expect(
      isTransientPublicConfigError({ response: { data: { code: 5002 } } }),
    ).toBe(false);
    expect(
      isTransientPublicConfigError(new Error('captcha plugin is unavailable')),
    ).toBe(false);
  });

  it('preserves internal routes without entering a redirect loop', () => {
    expect(maintenanceReturnPath('/tenant/order?q=1#test')).toBe(
      '/tenant/order?q=1#test',
    );
    for (const path of [
      '//example.org',
      String.raw`/\example.org`,
      '/maintenance?redirect=/x',
      '/domain-unavailable',
      null,
    ]) {
      expect(maintenanceReturnPath(path)).toBe('/');
    }
  });
});
