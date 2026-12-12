// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const sharedMocks = vi.hoisted(() => ({
  exposePluginShared: vi.fn(),
  imported: false,
}));

vi.mock('#/utils/plugin-shared', () => {
  sharedMocks.imported = true;
  return { exposePluginShared: sharedMocks.exposePluginShared };
});

vi.mock('#/utils/plugin-asset', () => ({
  buildPluginAssetUrl: (pluginName: string, path: string) =>
    `/plugin-assets/${pluginName}/${path}`,
  getPluginAssetAuthHeaders: () => ({}),
}));

function mockReleaseAssets(onScript: () => void): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({
      entry: 'assets/plugin.js',
      format: 'novus.plugin.release.v1',
    }),
  });
  vi.stubGlobal('fetch', fetchMock);

  vi.spyOn(document.head, 'append').mockImplementation((...nodes) => {
    for (const node of nodes) {
      if (!(node instanceof HTMLScriptElement)) continue;
      onScript();
      const pluginName = node.dataset.novusPlugin;
      if (!pluginName) throw new Error('Missing plugin name');
      const globalName = `NovusPlugin_${pluginName.replaceAll('-', '_')}`;
      (window as unknown as Record<string, unknown>)[globalName] = {
        setup: onScript,
      };
      queueMicrotask(() => node.dispatchEvent(new Event('load')));
    }
  });
  return fetchMock;
}

describe('first plugin shared bridge load', () => {
  beforeEach(() => {
    vi.resetModules();
    sharedMocks.imported = false;
    sharedMocks.exposePluginShared.mockReset();
    document.head.innerHTML = '';
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    delete (window as unknown as Record<string, unknown>)
      .NovusPlugin_demo_plugin;
    delete (window as unknown as Record<string, unknown>)
      .NovusPlugin_other_plugin;
  });

  it('shares the first initialization across concurrent plugins and exposes dependencies before script and setup', async () => {
    const { loadPluginComponents, pluginRuntimeEnv } =
      await import('../plugin-loader');
    expect(sharedMocks.imported).toBe(false);
    vi.spyOn(pluginRuntimeEnv, 'isDev').mockReturnValue(false);

    let ready = false;
    sharedMocks.exposePluginShared.mockImplementation(() => {
      ready = true;
    });
    const onScript = vi.fn(() => expect(ready).toBe(true));
    const fetchMock = mockReleaseAssets(onScript);

    await Promise.all([
      loadPluginComponents('demo-plugin', undefined, { endpoint: 'admin' }),
      loadPluginComponents('other-plugin', undefined, { endpoint: 'admin' }),
    ]);

    expect(sharedMocks.imported).toBe(true);
    expect(sharedMocks.exposePluginShared).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(onScript).toHaveBeenCalledTimes(4);
  });

  it('retries initialization on the next plugin load after the first attempt fails', async () => {
    const { loadPluginComponents, pluginRuntimeEnv } =
      await import('../plugin-loader');
    vi.spyOn(pluginRuntimeEnv, 'isDev').mockReturnValue(false);

    let ready = false;
    sharedMocks.exposePluginShared
      .mockImplementationOnce(() => {
        throw new Error('bridge unavailable');
      })
      .mockImplementation(() => {
        ready = true;
      });
    const onScript = vi.fn(() => expect(ready).toBe(true));
    const fetchMock = mockReleaseAssets(onScript);

    await expect(
      loadPluginComponents('demo-plugin', undefined, { endpoint: 'admin' }),
    ).rejects.toThrow('bridge unavailable');
    expect(fetchMock).not.toHaveBeenCalled();

    await loadPluginComponents('demo-plugin', undefined, {
      endpoint: 'admin',
    });

    expect(sharedMocks.exposePluginShared).toHaveBeenCalledTimes(2);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(onScript).toHaveBeenCalledTimes(2);
  });
});
