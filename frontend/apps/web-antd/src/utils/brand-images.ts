import type { BrandConfig } from '#/api/public/config';

import { toAbsoluteApiUrl } from '#/utils/image';

// Persist only the scoped entry point. Private objects get fresh signatures on access.
export function brandImageUrl(
  scope: 'platform' | 'tenant',
  id: string | undefined,
): string | undefined {
  const value = String(id ?? '').trim();
  if (!/^[1-9]\d{0,9}$/u.test(value)) return undefined;
  return (
    toAbsoluteApiUrl(`/api/public/${scope}/brand-images/${value}`) || undefined
  );
}

export function updateBrandHead(brand: BrandConfig) {
  let icon = document.querySelector<HTMLLinkElement>("link[rel~='icon']");
  if (!icon) {
    icon = document.createElement('link');
    icon.rel = 'icon';
    document.head.append(icon);
  }
  const favicon = brand.favicon || 'data:,';
  if (icon.getAttribute('href') !== favicon) icon.href = favicon;

  let description = document.querySelector<HTMLMetaElement>(
    "meta[name='description']",
  );
  if (!description) {
    description = document.createElement('meta');
    description.name = 'description';
    document.head.append(description);
  }
  description.content = brand.siteDescription || '';
}

export function showLoadingBrand(brand: BrandConfig) {
  const loading = document.querySelector('#__app-loading__');
  if (!loading || loading.classList.contains('hidden')) return;

  updateBrandHead(brand);
  document.title = brand.siteName || '';
  const logo = loading.querySelector('img');
  if (!logo) return;
  const dark = document.documentElement.classList.contains('dark');
  const preferred = (dark && brand.logoDark) || brand.logo;
  const fallback = preferred === brand.logo ? undefined : brand.logo;
  // Replace the element to discard late load/error events from a previous config.
  const image = logo.dataset.brand ? document.createElement('img') : logo;
  image.dataset.brand = 'active';
  const placeholder = loading.querySelector('span');
  if (placeholder) placeholder.textContent = '';
  image.alt = '';
  image.hidden = true;
  if (logo !== image) logo.replaceWith(image);
  if (!preferred) return;

  image.addEventListener('load', () => {
    if (image.hasAttribute('src')) image.hidden = false;
  });
  image.addEventListener('error', () => {
    if (!loading.contains(image)) return;
    image.hidden = true;
    if (fallback && image.getAttribute('src') === preferred) {
      image.src = fallback;
      return;
    }
    image.removeAttribute('src');
    if (placeholder) placeholder.textContent = brand.siteName || '';
  });
  image.src = preferred;
}
