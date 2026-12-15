import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { smartUploadFile as admin } from '#/api/admin/attachment';
import { smartUploadFile as tenant } from '#/api/tenant/attachment';
import { smartUploadFile as user } from '#/api/user/attachment';

import { kodoETag, uploadDirectObject } from '../attachment-direct-upload';

const client = vi.hoisted(() => ({ post: vi.fn(), upload: vi.fn() }));
vi.mock('#/utils/request', () => ({ requestClient: client }));
vi.mock('#/utils/file-hash', () => ({
  computeFileHash: async () => 'sha256:fixture',
}));
vi.mock('#/utils/download', () => ({ downloadBlob: vi.fn() }));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));

const ticket = {
  upload_id: 'a'.repeat(32),
  fields: { key: 'tenant/file', token: 'temporary' },
  expires_in: 600,
  upload_url: 'https://up-z2.qiniup.com',
};
const file = new File(['abc'], 'test.png', { type: 'image/png' });
const sent: FormData[] = [];
let status = 200;
class Transport extends EventTarget {
  status = status;
  upload = new EventTarget();
  withCredentials = true;
  open(method: string, destination: string) {
    expect([method, destination]).toEqual(['POST', ticket.upload_url]);
  }
  send(form: FormData) {
    expect(this.withCredentials).toBe(false);
    expect([...form.keys()]).toEqual(['token', 'key', 'file']);
    expect((form.get('file') as File).size).toBe(3);
    sent.push(form);
    this.dispatchEvent(new Event('load'));
    this.dispatchEvent(new Event('loadend'));
  }
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal('XMLHttpRequest', Transport);
  status = 200;
  sent.length = 0;
});
afterEach(() => vi.unstubAllGlobals());

it('matches native single and multiple block QETags', async () => {
  expect(await kodoETag(file)).toBe('FqmZPjZHBoFquj4lcXhQwmyc0Nid');
  expect(await kodoETag(new Blob([new Uint8Array(4_194_304), 'x']))).toBe(
    'lkq2TAsMi1D82woukKRsdUTI0dII',
  );
});
it('rejects third-party destinations and cancelled uploads', async () => {
  await expect(
    uploadDirectObject(
      { ...ticket, upload_url: `${ticket.upload_url}.invalid` },
      file,
    ),
  ).rejects.toThrow();
  const controller = new AbortController();
  controller.abort();
  await expect(
    uploadDirectObject(ticket, file, { signal: controller.signal }),
  ).rejects.toThrow();
  expect(sent).toHaveLength(0);
});

describe.each([admin, tenant, user])('browser attachment %#', (upload) => {
  it('only sends metadata to the application and retries confirmation without re-upload', async () => {
    client.post
      .mockResolvedValueOnce({ exists: false, direct_upload: true })
      .mockResolvedValueOnce(ticket)
      .mockRejectedValueOnce({ code: 'ETIMEDOUT' })
      .mockResolvedValueOnce({ attachment: { id: 78 } });
    const result = await upload({ file });
    expect(result.attachment.id).toBe(78);
    expect(sent).toHaveLength(1);
    expect(client.upload).not.toHaveBeenCalled();
    expect(client.post.mock.calls[1]?.[1]).toMatchObject({
      size: 3,
      filename: 'test.png',
      etag: 'FqmZPjZHBoFquj4lcXhQwmyc0Nid',
    });
    for (const call of client.post.mock.calls.slice(2))
      expect(call[1]).toEqual({ upload_id: ticket.upload_id });
  });
  it('aborts a failed form without fallback to application transport', async () => {
    status = 503;
    client.post
      .mockResolvedValueOnce({ exists: false, direct_upload: true })
      .mockResolvedValueOnce(ticket)
      .mockResolvedValueOnce({});
    await expect(upload({ file })).rejects.toThrow();
    expect(client.post.mock.calls.at(-1)?.[0]).toMatch(/direct-upload\/abort$/);
    expect(client.upload).not.toHaveBeenCalled();
  });
});
