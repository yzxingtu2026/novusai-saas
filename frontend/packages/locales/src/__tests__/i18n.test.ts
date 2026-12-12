import { describe, expect, it } from 'vitest';

import { loadLocalesMapFromDir } from '../i18n';

describe('locale module loading', () => {
  it('imports files concurrently and preserves source order when merging', async () => {
    const importsStarted: string[] = [];
    let resolveChild: (module: unknown) => void = () => {};
    let resolveParent: (module: unknown) => void = () => {};

    const localeLoaders = loadLocalesMapFromDir(
      /^\.\/langs\/([^/]+)\/(.*)\.json$/,
      {
        './langs/zh-CN/tenant/system.json': () => {
          importsStarted.push('child');
          return new Promise((resolve) => {
            resolveChild = resolve;
          });
        },
        './langs/zh-CN/tenant.json': () => {
          importsStarted.push('parent');
          return new Promise((resolve) => {
            resolveParent = resolve;
          });
        },
      },
    );

    const loading = localeLoaders['zh-CN']();
    expect(importsStarted).toEqual(['child', 'parent']);

    resolveParent({
      default: { system: { source: 'parent', parentOnly: true } },
    });
    resolveChild({
      default: { system: { source: 'child', childOnly: true } },
    });

    const result = await loading;
    expect(result.default).toEqual({
      tenant: {
        system: {
          source: 'parent',
          parentOnly: true,
        },
      },
    });
  });
});
