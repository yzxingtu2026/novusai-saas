import { beforeEach, describe, expect, it, vi } from 'vitest';

import { impersonateLoginApi, tenantRefreshTokenApi } from '../auth';

const requestMocks = vi.hoisted(() => ({
  post: vi.fn(),
}));

vi.mock('#/utils/request', () => ({
  baseRequestClient: {
    post: requestMocks.post,
  },
  requestClient: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
  },
}));

vi.mock('#/locales', () => ({
  $t: (key: string) => key,
}));

describe('tenant auth fallback message scopes', () => {
  beforeEach(() => {
    requestMocks.post.mockReset();
    requestMocks.post.mockResolvedValue({
      data: { code: 5000, data: null, message: '' },
    });
  });

  it('uses tenant auth text for a refresh failure', async () => {
    await expect(
      tenantRefreshTokenApi('expired-refresh-token'),
    ).rejects.toThrow('tenant.auth.refreshFailed');
  });

  it('keeps the impersonation failure message in the impersonation scope', async () => {
    await expect(
      impersonateLoginApi('expired-impersonation-token'),
    ).rejects.toThrow('tenant.impersonate.loginFailed');
  });
});
