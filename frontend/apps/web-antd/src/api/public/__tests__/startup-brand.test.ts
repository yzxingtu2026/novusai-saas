// @vitest-environment happy-dom
// Test type: behavioral
import { flushPromises } from '@vue/test-utils';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import shell from '../../../../index.html?raw';
import loading from '../../../../loading.html?raw';
import { getPlatformPublicConfigApi, getTenantPublicConfigApi, preloadPublicBrand } from '../config';

const get = vi.hoisted(() => vi.fn());
vi.mock('#/utils/request', () => ({ baseRequestClient: { get } }));
vi.mock('#/utils/api-url', () => ({ getAppApiUrl: () => '' }));

const platform = {
  site_name: 'Platform',
  site_logo: '1',
  site_favicon: '2',
  logo_dark: '3',
};
const tenant = {
  login_title: 'Tenant',
  logo_url: '6',
  favicon_url: '7',
  logo_dark_url: '8',
};
const response = (data: unknown) => ({ data: { code: 0, data } });

describe('first branded frame', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_PLATFORM_DOMAINS', '');
    get.mockReset();
    document.head.innerHTML = '<title></title><link rel="icon" href="data:," />';
    document.body.innerHTML = loading;
    localStorage.setItem('__applied_brand_config__', JSON.stringify({ logo: '/previous.png' }));
  });
  afterEach(() => {
    document.head.innerHTML = '';
    document.body.innerHTML = '';
    document.documentElement.classList.remove('dark');
    localStorage.removeItem('__applied_brand_config__');
    vi.unstubAllEnvs();
  });

  it('keeps the initial HTML neutral and never paints the platform while a tenant is pending', async () => {
    expect(shell).not.toMatch(/<title>[^<]+|favicon\.ico|NovusAI SaaS Platform/);
    expect(loading).not.toContain('novus-grad');
    document.documentElement.classList.add('dark');
    let finish!: (value: unknown) => void;
    get.mockResolvedValueOnce(response(platform)).mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const ready = preloadPublicBrand();
    const pendingPlatform = getPlatformPublicConfigApi();
    await flushPromises();
    const logo = document.querySelector('img');
    if (!logo) throw new Error('Missing loading image placeholder');
    expect(logo.hasAttribute('src')).toBe(false);
    expect(document.title).toBe('');
    expect(document.querySelector('link')?.getAttribute('href')).toBe('data:,');
    const pendingTenant = getTenantPublicConfigApi();
    finish(response(tenant));
    await Promise.all([ready, pendingPlatform, pendingTenant]);
    expect(document.title).toBe('Tenant');
    expect(logo.getAttribute('src')).toBe('/api/public/tenant/brand-images/8');
    expect(document.querySelector('link')?.getAttribute('href')).toBe('/api/public/tenant/brand-images/7');
    logo.dispatchEvent(new Event('load'));
    expect(logo.hidden).toBe(false);
    expect(get.mock.calls.map(([url]) => url)).toEqual(['/api/public/platform/config', '/api/public/tenant/config']);
    get.mockResolvedValueOnce(response({ ...tenant, logo_url: '17' }));
    const latest = await getTenantPublicConfigApi();
    expect(latest.brand.logo).toBe('/api/public/tenant/brand-images/17');
  });

  it.each(['env', 'alias'])('loads platform settings from a normalized %s host only once', async (mode) => {
    const alias = `${window.location.hostname.toUpperCase()  }.`;
    if (mode === 'env') vi.stubEnv('VITE_PLATFORM_DOMAINS', alias);
    get.mockResolvedValueOnce(response({ ...platform, platform_domains: mode === 'alias' ? [alias] : [] }));
    await preloadPublicBrand();
    await getPlatformPublicConfigApi();
    expect(get).toHaveBeenCalledTimes(1);
    expect(document.title).toBe('Platform');
    expect(document.querySelector('img')?.getAttribute('src')).toBe('/api/public/platform/brand-images/1');
    expect(document.querySelector('link')?.getAttribute('href')).toBe('/api/public/platform/brand-images/2');
  });

  it('does not expose the platform as a fallback on an unknown domain', async () => {
    get.mockResolvedValueOnce(response(platform)).mockRejectedValueOnce(new Error('unregistered'));
    await expect(preloadPublicBrand()).rejects.toThrow('unregistered');
    await getPlatformPublicConfigApi();
    await expect(getTenantPublicConfigApi()).rejects.toThrow('unregistered');
    expect(document.title).toBe('');
    expect(document.querySelector('img')?.hasAttribute('src')).toBe(false);
    expect(document.querySelector('link')?.getAttribute('href')).toBe('data:,');
  });
});
