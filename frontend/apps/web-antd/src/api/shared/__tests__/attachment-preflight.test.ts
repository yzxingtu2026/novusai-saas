import { beforeEach, describe, expect, it, vi } from 'vitest';

import { smartUploadFile as admin } from '#/api/admin/attachment';
import { smartUploadFile as tenant } from '#/api/tenant/attachment';
import { smartUploadFile as user } from '#/api/user/attachment';

const client = vi.hoisted(() => ({ post: vi.fn(), upload: vi.fn() }));
vi.mock('#/utils/request', () => ({ requestClient: client }));
vi.mock('#/utils/file-hash', () => ({
  computeFileHash: async () => 'sha256:fixture',
}));
vi.mock('#/utils/download', () => ({ downloadBlob: vi.fn() }));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));

describe.each([admin, tenant, user])('attachment preflight %#', (upload) => {
  const file = new File(['example'], 'example.png', { type: 'image/png' });
  beforeEach(() => vi.resetAllMocks());

  it('reuses the checked file after a slow read', async () => {
    client.post.mockResolvedValueOnce({ exists: true, attachment: { id: 77 } });
    const result = await upload({ file });
    expect(result.attachment.id).toBe(77);
    expect(client.post.mock.calls[0]?.[2]?.timeout).toBe(120_000);
    expect(client.upload).not.toHaveBeenCalled();
  });

  it('uploads on an explicit miss', async () => {
    client.post.mockResolvedValueOnce({ exists: false, attachment: null });
    client.upload.mockResolvedValueOnce({ attachment: { id: 78 } });
    const result = await upload({ file });
    expect(result.attachment.id).toBe(78);
    expect(client.upload).toHaveBeenCalledTimes(1);
  });

  it.each([503, 'timeout'])('stops on %s', async (status) => {
    const failure = new Error(String(status));
    client.post.mockRejectedValueOnce(failure);
    await expect(upload({ file })).rejects.toBe(failure);
    expect(client.post).toHaveBeenCalledTimes(1);
    expect(client.upload).not.toHaveBeenCalled();
  });

  it('does not send bytes when confirmation is incomplete or cancelled', async () => {
    client.post.mockResolvedValueOnce({ exists: true });
    await expect(upload({ file })).rejects.toThrow('common.requestFailed');
    const controller = new AbortController();
    client.post.mockImplementationOnce(() => {
      controller.abort();
      return { exists: false };
    });
    await expect(
      upload({ file }, undefined, { signal: controller.signal }),
    ).rejects.toThrow();
    expect(client.upload).not.toHaveBeenCalled();
  });
});
