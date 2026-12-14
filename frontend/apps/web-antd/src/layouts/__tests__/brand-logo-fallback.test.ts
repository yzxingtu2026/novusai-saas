// @vitest-environment happy-dom
// Test type: behavioral
import { mount } from '@vue/test-utils';
import { nextTick, reactive } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

import { showLoadingBrand } from '#/utils/brand-images';

import VbenLogo from '../../../../../packages/@core/ui-kit/shadcn-ui/src/components/logo/logo.vue';
import AdminAuth from '../admin-auth.vue';
import Auth from '../auth.vue';
import TenantAuth from '../tenant-auth.vue';
import UserAuth from '../user-auth.vue';

const { state } = vi.hoisted(() => ({
  state: {} as {
    preferences: {
      app: { name: string };
      copyright: object;
      logo: { source: string; sourceDark: string };
      theme: { mode: string };
      widget: object;
    };
  },
}));

vi.mock('@vben/preferences', () => ({
  get preferences() {
    return state.preferences;
  },
  updatePreferences: vi.fn(),
  usePreferences: () => ({ isDark: { value: true } }),
}));
vi.mock('@vben/layouts', () => ({ LanguageToggle: {}, ThemeToggle: {} }));
vi.mock('@vben/icons', () => ({ IconifyIcon: { template: '<i />' } }));
vi.mock('#/locales', () => ({ $t: (key: string) => key }));
vi.mock('#/store/shared/public-config', () => ({
  usePublicConfigStore: () => ({}),
}));
vi.mock('#/store', () => ({
  usePublicConfigStore: () => ({
    isDomainTenantDomain: true,
    detectDomainType: async () => {},
    loadTenantConfig: async () => {},
    tenantBrand: {
      siteName: 'Saved name',
      logo: '/ordinary',
      logoDark: '/dark',
    },
  }),
}));
vi.mock('#/utils/image', () => ({ toAbsoluteApiUrl: (url: string) => url }));
vi.mock('vue-router', () => ({
  RouterLink: { template: '<a><slot /></a>' },
  RouterView: { template: '<div />' },
  useRoute: () => ({ meta: {}, path: '/auth/register' }),
}));

describe('fallback for unavailable brand images', () => {
  beforeEach(() => {
    state.preferences = reactive({
      app: { name: 'Saved name' },
      copyright: {},
      logo: { source: '/ordinary', sourceDark: '/dark' },
      theme: { mode: 'dark' },
      widget: {},
    });
  });

  it.each([
    ['platform', AdminAuth],
    ['tenant', TenantAuth],
    ['customer login', UserAuth],
    ['customer registration', Auth],
  ] as const)(
    'hides failed images and preserves the %s name',
    async (_, component) => {
      const wrapper = mount(component, {
        global: { stubs: { RouterView: true } },
      });
      try {
        expect(wrapper.get('img').attributes('src')).toBe('/dark');
        await wrapper.get('img').trigger('error');
        expect(wrapper.get('img').attributes('src')).toBe('/ordinary');
        await wrapper.get('img').trigger('error');
        expect(wrapper.find('img').exists()).toBe(false);
        expect(wrapper.text()).toContain('Saved name');
        state.preferences.theme.mode = 'light';
        await nextTick();
        expect(wrapper.get('img').attributes('src')).toBe('/ordinary');
      } finally {
        wrapper.unmount();
      }
    },
  );

  it('does not repeat a duplicate source and forgets failures after settings change', async () => {
    state.preferences.logo.sourceDark = '/ordinary';
    const wrapper = mount(TenantAuth, {
      global: { stubs: { RouterView: true } },
    });
    try {
      await wrapper.get('img').trigger('error');
      expect(wrapper.find('img').exists()).toBe(false);
      state.preferences.logo.sourceDark = '/new';
      await nextTick();
      expect(wrapper.get('img').attributes('src')).toBe('/new');
    } finally {
      wrapper.unmount();
    }
  });

  it('uses a name even in a collapsed backend sidebar, and retries on theme change', async () => {
    const wrapper = mount(VbenLogo, {
      props: {
        srcDark: '/dark',
        src: '/ordinary',
        theme: 'dark',
        text: 'Saved name',
        collapsed: true,
      },
    });
    try {
      expect(wrapper.get('img').attributes('src')).toBe('/dark');
      await wrapper.get('img').trigger('error');
      expect(wrapper.get('img').attributes('src')).toBe('/ordinary');
      await wrapper.get('img').trigger('error');
      expect(wrapper.find('img').exists()).toBe(false);
      expect(wrapper.text()).toBe('Saved name');
      await wrapper.setProps({ theme: 'light', src: '/replacement' });
      expect(wrapper.get('img').attributes('src')).toBe('/replacement');
    } finally {
      wrapper.unmount();
    }
  });

  it('keeps a failed splash hidden, then uses only the current brand name', () => {
    document.documentElement.classList.add('dark');
    document.body.innerHTML =
      '<div id="__app-loading__"><img hidden alt=""><span></span></div>';
    try {
      showLoadingBrand({
        siteName: 'Saved name',
        logo: '/ordinary',
        logoDark: '/dark',
      });
      const image = document.querySelector('img');
      if (!image) throw new Error('Missing logo element');
      expect(image.getAttribute('src')).toBe('/dark');
      image.dispatchEvent(new Event('error'));
      expect(image.getAttribute('src')).toBe('/ordinary');
      image.dispatchEvent(new Event('error'));
      expect(image.hidden).toBe(true);
      expect(image.hasAttribute('src')).toBe(false);
      expect(document.body.textContent).toBe('Saved name');
      showLoadingBrand({ siteName: 'Next', logo: '/replacement' });
      image.dispatchEvent(new Event('load'));
      image.dispatchEvent(new Event('error'));
      expect(document.body.textContent).toBe('');
      expect(document.querySelector('img')?.getAttribute('src')).toBe(
        '/replacement',
      );
    } finally {
      document.documentElement.classList.remove('dark');
      document.body.innerHTML = '';
    }
  });
});
