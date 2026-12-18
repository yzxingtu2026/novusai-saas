// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createVersionMonitor } from '../../../../packages/effects/layouts/src/widgets/check-updates/version-monitor';

describe('application version changes', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('ignores outages and defers updates until the user confirms', async () => {
    vi.useFakeTimers();
    const open = vi.fn();
    const reload = vi.fn();
    const monitor = createVersionMonitor('/', 1, open, reload);
    const response = (etag: string, ok = true) => ({
      headers: new Headers({ etag }),
      ok,
    });
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(response('v1'))
      .mockResolvedValueOnce(response('maintenance', false))
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValue(response('v2'));
    vi.stubGlobal('fetch', fetch);
    monitor.start();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(open).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(open).toHaveBeenCalledOnce();
    monitor.defer();
    await vi.advanceTimersByTimeAsync(240_000);
    expect(open).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(open).toHaveBeenCalledTimes(2);
    expect(reload).not.toHaveBeenCalled();
    monitor.confirm();
    monitor.confirm();
    expect(reload).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetch).toHaveBeenCalledTimes(5);
  });
});
