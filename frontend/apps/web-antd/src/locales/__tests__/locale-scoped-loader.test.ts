import { createApp } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

function getNestedMessage(messages: unknown, path: string): unknown {
  let current = messages;
  for (const segment of path.split('.')) {
    if (!current || typeof current !== 'object') {
      return current;
    }
    current = (current as Record<string, unknown>)[segment];
  }
  return current;
}

describe('scoped locale loader', () => {
  beforeEach(() => {
    vi.resetModules();
  });

  it('keeps shared and root user text in base while loading endpoint text on demand', async () => {
    const { ensureLocaleScope, i18n } = await import('../index');
    const getLocaleMessage = (path: string) =>
      getNestedMessage(i18n.global.getLocaleMessage('zh-CN'), path);

    await ensureLocaleScope('zh-CN', 'base');

    expect(getLocaleMessage('shared.auth.login')).toBe('登录');
    expect(getLocaleMessage('user.home.title')).toBe('AI 服务门户');
    expect(getLocaleMessage('public.platformHome.title')).toBeUndefined();
    expect(getLocaleMessage('admin.auth.title')).toBeUndefined();
    expect(getLocaleMessage('tenant.dashboard.title')).toBeUndefined();

    await ensureLocaleScope('zh-CN', 'public');
    expect(getLocaleMessage('public.platformHome.title')).toBe('平台公开首页');
    expect(getLocaleMessage('admin.auth.title')).toBeUndefined();

    await ensureLocaleScope('zh-CN', 'admin-auth');
    expect(getLocaleMessage('admin.auth.title')).toBe('平台管理系统');
    expect(getLocaleMessage('admin.dashboard.title')).toBeUndefined();
    expect(getLocaleMessage('tenant.auth.title')).toBeUndefined();

    await ensureLocaleScope('zh-CN', 'admin');
    expect(getLocaleMessage('admin.dashboard.title')).toBe('控制台');
    expect(getLocaleMessage('tenant.auth.title')).toBeUndefined();
  });

  it('fills the current page dictionary after language changes and same-language endpoint navigation', async () => {
    const {
      ensureLocaleScope,
      i18n,
      loadLocaleMessages,
      setActiveLocaleScope,
      setupI18n,
    } = await import('../index');
    const getLocaleMessage = (locale: string, path: string) =>
      getNestedMessage(i18n.global.getLocaleMessage(locale), path);

    setActiveLocaleScope('admin-auth');
    await setupI18n(createApp({}), { defaultLocale: 'zh-CN' });
    expect(getLocaleMessage('zh-CN', 'admin.auth.title')).toBe('平台管理系统');
    expect(getLocaleMessage('zh-CN', 'admin.dashboard.title')).toBeUndefined();

    await loadLocaleMessages('en-US');
    expect(getLocaleMessage('en-US', 'admin.auth.title')).toBe(
      'Platform Administration',
    );
    expect(getLocaleMessage('en-US', 'admin.dashboard.title')).toBeUndefined();

    setActiveLocaleScope('admin');
    await ensureLocaleScope('en-US', 'admin');
    expect(getLocaleMessage('en-US', 'admin.dashboard.title')).toBe(
      'Dashboard',
    );

    setActiveLocaleScope('tenant-auth');
    await ensureLocaleScope('en-US', 'tenant-auth');
    expect(getLocaleMessage('en-US', 'tenant.auth.title')).toBe(
      'Tenant Management',
    );

    await loadLocaleMessages('zh-CN');
    expect(getLocaleMessage('zh-CN', 'tenant.auth.title')).toBe('企业管理系统');
    expect(getLocaleMessage('zh-CN', 'admin.dashboard.title')).toBeUndefined();

    setActiveLocaleScope('admin');
    await ensureLocaleScope('zh-CN', 'admin');
    expect(getLocaleMessage('zh-CN', 'admin.dashboard.title')).toBe('控制台');
  });

  it('loads shared member panel text in the authenticated tenant locale scope', async () => {
    const { i18n, loadLocaleMessages, setActiveLocaleScope, setupI18n } =
      await import('../index');
    const { resolveLocaleScope } = await import('../locale-scope');
    const tenantScope = resolveLocaleScope({
      endpoint: 'tenant',
      hasToken: true,
      isLoginRoute: false,
      isPublicRoute: false,
      path: '/tenant/system/organization',
    });

    setActiveLocaleScope(tenantScope);
    await setupI18n(createApp({}), { defaultLocale: 'zh-CN' });

    const getLocaleMessage = (locale: string, path: string) =>
      getNestedMessage(i18n.global.getLocaleMessage(locale), path);
    const memberFormTranslationKeys = [
      'createTitle',
      'editTitle',
      'username',
      'nickname',
      'password',
      'email',
      'phone',
      'newPassword',
      'confirmPassword',
      'resetPassword',
      'placeholder.username',
      'placeholder.nickname',
      'placeholder.password',
      'placeholder.email',
      'placeholder.phone',
      'placeholder.newPassword',
      'placeholder.confirmPassword',
      'help.usernameEdit',
      'help.usernameCreate',
      'validation.passwordMin',
      'validation.confirmRequired',
      'validation.passwordMismatch',
      'messages.avatarUpdated',
      'messages.avatarFailed',
      'messages.avatarTypeError',
      'messages.avatarSizeError',
      'messages.resetPasswordSuccess',
      'messages.resetPasswordFor',
      'messages.missingOrgNode',
    ];
    const expectMemberFormTranslations = (locale: string) => {
      for (const key of memberFormTranslationKeys) {
        expect(
          getLocaleMessage(locale, `shared.memberPanel.form.${key}`),
        ).toEqual(expect.any(String));
      }
    };

    expect(tenantScope).toBe('tenant');
    expectMemberFormTranslations('zh-CN');
    expect(
      getLocaleMessage('zh-CN', 'shared.memberPanel.form.createTitle'),
    ).toBe('新增账号');
    expect(
      getLocaleMessage('zh-CN', 'shared.memberPanel.form.resetPassword'),
    ).toBe('重置密码');
    expect(
      getLocaleMessage(
        'zh-CN',
        'shared.memberPanel.form.validation.passwordMin',
      ),
    ).toBe('密码长度不能少于6位');
    expect(
      getLocaleMessage('zh-CN', 'shared.memberPanel.form.placeholder.username'),
    ).toBe('请输入用户名');
    expect(
      getLocaleMessage(
        'zh-CN',
        'shared.memberPanel.form.messages.avatarUpdated',
      ),
    ).toBe('头像已更新');
    expect(
      getLocaleMessage(
        'zh-CN',
        'shared.memberPanel.form.messages.missingOrgNode',
      ),
    ).toBe('缺少组织节点信息，无法重置密码');
    expect(
      getLocaleMessage('zh-CN', 'admin.system.admin.username'),
    ).toBeUndefined();

    await loadLocaleMessages('en-US');

    expectMemberFormTranslations('en-US');
    expect(
      getLocaleMessage('en-US', 'shared.memberPanel.form.createTitle'),
    ).toBe('Create Account');
    expect(
      getLocaleMessage(
        'en-US',
        'shared.memberPanel.form.messages.resetPasswordFor',
      ),
    ).toBe('Resetting password for user "{name}"');
    expect(
      getLocaleMessage(
        'en-US',
        'shared.memberPanel.form.validation.passwordMismatch',
      ),
    ).toBe('Passwords do not match');
    expect(
      getLocaleMessage(
        'en-US',
        'shared.memberPanel.form.messages.missingOrgNode',
      ),
    ).toBe(
      'Organization node information is missing, so the password cannot be reset',
    );
    expect(
      getLocaleMessage('en-US', 'admin.system.admin.username'),
    ).toBeUndefined();
  });

  it('loads tenant agent role and shared optional text without the admin dictionary', async () => {
    const { i18n, setActiveLocaleScope, setupI18n } = await import('../index');
    const { resolveLocaleScope } = await import('../locale-scope');
    const tenantScope = resolveLocaleScope({
      endpoint: 'tenant',
      hasToken: true,
      isLoginRoute: false,
      isPublicRoute: false,
      path: '/tenant/ai/agents',
    });

    setActiveLocaleScope(tenantScope);
    await setupI18n(createApp({}), { defaultLocale: 'zh-CN' });

    const getLocaleMessage = (locale: string, path: string) =>
      getNestedMessage(i18n.global.getLocaleMessage(locale), path);
    const expectTenantAgentTranslations = (locale: string) => {
      expect(getLocaleMessage(locale, 'tenant.ai.agent.roleMode.all')).toEqual(
        expect.any(String),
      );
      expect(
        getLocaleMessage(locale, 'tenant.ai.agent.roleMode.specific'),
      ).toEqual(expect.any(String));
      expect(getLocaleMessage(locale, 'common.optional')).toEqual(
        expect.any(String),
      );
      expect(
        getLocaleMessage(locale, 'admin.ai.agent.roleMode.all'),
      ).toBeUndefined();
    };

    expect(tenantScope).toBe('tenant');
    expectTenantAgentTranslations('zh-CN');
    expect(getLocaleMessage('zh-CN', 'tenant.ai.agent.roleMode.all')).toBe(
      '全部可用角色',
    );
    expect(getLocaleMessage('zh-CN', 'tenant.ai.agent.roleMode.specific')).toBe(
      '指定角色',
    );
    expect(getLocaleMessage('zh-CN', 'common.optional')).toBe('可选');

    await setupI18n(createApp({}), { defaultLocale: 'en-US' });
    expectTenantAgentTranslations('en-US');
    expect(getLocaleMessage('en-US', 'tenant.ai.agent.roleMode.all')).toBe(
      'All roles',
    );
    expect(getLocaleMessage('en-US', 'tenant.ai.agent.roleMode.specific')).toBe(
      'Specific roles',
    );
    expect(getLocaleMessage('en-US', 'common.optional')).toBe('Optional');
  });

  it('loads admin knowledge base strategy labels without the tenant dictionary', async () => {
    const { i18n, setActiveLocaleScope, setupI18n } = await import('../index');
    const adminTranslations = {
      'zh-CN': {
        paragraph: '段落分块',
        recursive: '递归分块',
        semantic: '语义分块',
        sentence: '句子分块',
      },
      'en-US': {
        paragraph: 'Paragraph',
        recursive: 'Recursive',
        semantic: 'Semantic',
        sentence: 'Sentence',
      },
    } as const;

    setActiveLocaleScope('admin');

    for (const [locale, translations] of Object.entries(adminTranslations)) {
      await setupI18n(createApp({}), {
        defaultLocale: locale as 'en-US' | 'zh-CN',
      });

      const localeMessages = i18n.global.getLocaleMessage(locale);
      const adminDetail = getNestedMessage(
        localeMessages,
        'admin.ai.agent.detail.kbChunkStrategyOptions',
      );
      expect(adminDetail).toEqual(translations);
      expect(
        getNestedMessage(localeMessages, 'tenant.knowledgeBase'),
      ).toBeUndefined();
      expect(
        i18n.global.t('admin.ai.agent.detail.kbChunkStrategyOptions.semantic'),
      ).toBe(translations.semantic);
    }
  });

  it('loads the shared operation label for tenant monitoring without admin text', async () => {
    const { i18n, loadLocaleMessages, setActiveLocaleScope, setupI18n } =
      await import('../index');
    const { resolveLocaleScope } = await import('../locale-scope');
    const tenantScope = resolveLocaleScope({
      endpoint: 'tenant',
      hasToken: true,
      isLoginRoute: false,
      isPublicRoute: false,
      path: '/tenant/ai/call-logs',
    });

    setActiveLocaleScope(tenantScope);
    await setupI18n(createApp({}), { defaultLocale: 'zh-CN' });

    const getLocaleMessage = (locale: string, path: string) =>
      getNestedMessage(i18n.global.getLocaleMessage(locale), path);

    expect(tenantScope).toBe('tenant');
    expect(getLocaleMessage('zh-CN', 'shared.common.operation')).toBe('操作');
    expect(getLocaleMessage('zh-CN', 'admin.common.operation')).toBeUndefined();

    await loadLocaleMessages('en-US');

    expect(getLocaleMessage('en-US', 'shared.common.operation')).toBe(
      'Operation',
    );
    expect(getLocaleMessage('en-US', 'admin.common.operation')).toBeUndefined();
  });

  it('resolves shared tenant labels without loading the admin dictionary', async () => {
    const { i18n, setActiveLocaleScope, setupI18n } = await import('../index');
    const { resolveLocaleScope } = await import('../locale-scope');
    const tenantScope = resolveLocaleScope({
      endpoint: 'tenant',
      hasToken: true,
      isLoginRoute: false,
      isPublicRoute: false,
      path: '/tenant/system/organization',
    });
    const translations = {
      'zh-CN': {
        'common.disable': '禁用',
        'common.enable': '启用',
        'shared.common.retry': '重试',
        'shared.common.unknown': '未知',
        'common.globalAiChat.scrollToBottom': '滚动到底部',
      },
      'en-US': {
        'common.disable': 'Disable',
        'common.enable': 'Enable',
        'shared.common.retry': 'Retry',
        'shared.common.unknown': 'Unknown',
        'common.globalAiChat.scrollToBottom': 'Scroll to bottom',
      },
    } as const;

    expect(tenantScope).toBe('tenant');
    setActiveLocaleScope(tenantScope);

    for (const [locale, messages] of Object.entries(translations)) {
      await setupI18n(createApp({}), {
        defaultLocale: locale as 'en-US' | 'zh-CN',
      });

      for (const [key, expected] of Object.entries(messages)) {
        expect(
          getNestedMessage(i18n.global.getLocaleMessage(locale), key),
        ).toBe(expected);
        expect(i18n.global.t(key)).toBe(expected);
      }
      expect(i18n.global.t('admin.common.enable')).toBe('admin.common.enable');
      expect(i18n.global.t('admin.common.disable')).toBe(
        'admin.common.disable',
      );
      expect(
        getNestedMessage(i18n.global.getLocaleMessage(locale), 'admin'),
      ).toBeUndefined();
    }
  });
});
