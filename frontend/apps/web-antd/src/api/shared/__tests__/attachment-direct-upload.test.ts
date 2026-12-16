import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { smartUploadFile as admin } from '#/api/admin/attachment';
import { smartUploadFile as tenant } from '#/api/tenant/attachment';
import { smartUploadFile as user } from '#/api/user/attachment';

import {
  describeDirectFile,
  kodoETag,
  uploadDirectObject,
} from '../attachment-direct-upload';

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
const psdHeader = new Uint8Array([0x38, 0x42, 0x50, 0x53, 0, 1]);
const psdFile = (name: string, type = '') =>
  new File([psdHeader, 'synthetic pixels'], name, { type });
const sent: FormData[] = [];
let status = 200;
let onSend: (() => void) | undefined;
class Transport extends EventTarget {
  aborted = false;
  status = status;
  upload = new EventTarget();
  withCredentials = true;
  abort() {
    this.aborted = true;
    this.dispatchEvent(new Event('abort'));
    this.dispatchEvent(new Event('loadend'));
  }
  open(method: string, destination: string) {
    expect([method, destination]).toEqual(['POST', ticket.upload_url]);
  }
  send(form: FormData) {
    expect(this.withCredentials).toBe(false);
    expect([...form.keys()]).toEqual(['token', 'key', 'file']);
    sent.push(form);
    onSend?.();
    if (this.aborted) return;
    this.dispatchEvent(new Event('load'));
    this.dispatchEvent(new Event('loadend'));
  }
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal('XMLHttpRequest', Transport);
  status = 200;
  onSend = undefined;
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

it.each([
  ['empty browser MIME', psdFile('art.psd')],
  ['uppercase extension', psdFile('art.PsD', 'application/octet-stream')],
  ['legacy MIME', psdFile('art.psd', 'image/x-photoshop')],
])('normalizes PSD from %s', async (_case, candidate) => {
  const descriptor = await describeDirectFile(candidate);
  expect(descriptor.mime_type).toBe('image/vnd.adobe.photoshop');
  expect(descriptor.filename).toBe(candidate.name);
});

it('leaves non-PSD files on the existing MIME path', async () => {
  const typed = await describeDirectFile(file);
  const renamed = await describeDirectFile(psdFile('renamed.bin'));
  const misleading = await describeDirectFile(
    new File(['synthetic'], 'bad.psd'),
  );
  expect(renamed.mime_type).toBe('application/octet-stream');
  expect(misleading.mime_type).toBe('application/octet-stream');
  const empty = await describeDirectFile(new File(['x'], 'plain.bin'));
  const invalid = await describeDirectFile(
    new File(['x'], 'plain.bin', { type: 'bad' }),
  );
  const nearMatch = await describeDirectFile(
    new File([new Uint8Array([0x38, 0x42, 0x50, 0x53, 0, 2])], 'near.bin'),
  );
  expect(typed.mime_type).toBe('image/png');
  expect(empty.mime_type).toBe('application/octet-stream');
  expect(invalid.mime_type).toBe('application/octet-stream');
  expect(nearMatch.mime_type).toBe('application/octet-stream');
});

it('preserves the native multi-block digest while inspecting a PSD header', async () => {
  const candidate = new File(
    [psdHeader, new Uint8Array(4_194_304), 'tail'],
    'large.PSD',
  );
  const descriptor = await describeDirectFile(candidate);
  expect(descriptor.etag).toBe(await kodoETag(candidate));
  expect(descriptor.etag).toHaveLength(28);
  expect(descriptor.mime_type).toBe('image/vnd.adobe.photoshop');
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
  it('uses the normalized PSD MIME for both authorization and the form file', async () => {
    const candidate = psdFile('source.PSD', 'image/x-photoshop');
    client.post
      .mockResolvedValueOnce({ exists: false, direct_upload: true })
      .mockResolvedValueOnce(ticket)
      .mockResolvedValueOnce({ attachment: { id: 78 } });
    await upload({ file: candidate });
    expect(client.post.mock.calls[1]?.[1]).toMatchObject({
      mime_type: 'image/vnd.adobe.photoshop',
      filename: 'source.PSD',
      size: candidate.size,
    });
    expect((sent[0]?.get('file') as File).type).toBe(
      'image/vnd.adobe.photoshop',
    );
    expect((sent[0]?.get('file') as File).size).toBe(candidate.size);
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
  it('aborts a ticket when upload is cancelled', async () => {
    const controller = new AbortController();
    onSend = () => controller.abort();
    client.post
      .mockResolvedValueOnce({ exists: false, direct_upload: true })
      .mockResolvedValueOnce(ticket)
      .mockResolvedValueOnce({});
    await expect(
      upload({ file: psdFile('cancel.psd') }, undefined, {
        signal: controller.signal,
      }),
    ).rejects.toThrow();
    await vi.waitFor(() =>
      expect(client.post.mock.calls.at(-1)?.[0]).toMatch(
        /direct-upload\/abort$/,
      ),
    );
    expect(client.upload).not.toHaveBeenCalled();
  });
});

it('does not request a ticket when PSD header inspection fails', async () => {
  const candidate = psdFile('broken.psd');
  vi.spyOn(candidate, 'slice').mockImplementationOnce(() => {
    throw new Error('synthetic read failure');
  });
  client.post.mockResolvedValueOnce({ exists: false, direct_upload: true });
  await expect(admin({ file: candidate })).rejects.toThrow(
    'synthetic read failure',
  );
  expect(client.post).toHaveBeenCalledTimes(1);
  expect(sent).toHaveLength(0);
});

it('does not request a ticket when cancelled during PSD header inspection', async () => {
  const candidate = psdFile('cancel-before-init.psd');
  const controller = new AbortController();
  const head = new Blob([psdHeader]);
  vi.spyOn(head, 'arrayBuffer').mockImplementation(async () => {
    controller.abort();
    return psdHeader.buffer;
  });
  vi.spyOn(candidate, 'slice').mockReturnValueOnce(head);
  client.post.mockResolvedValueOnce({ exists: false, direct_upload: true });
  await expect(
    admin({ file: candidate }, undefined, { signal: controller.signal }),
  ).rejects.toThrow();
  expect(client.post).toHaveBeenCalledTimes(1);
  expect(sent).toHaveLength(0);
});
