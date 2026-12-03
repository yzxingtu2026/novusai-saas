import { expect, it } from 'vitest';

import {
  readLoginProviderReturn,
  resolveWeComAuthorization,
} from '#/utils/login-provider-navigation';

it('recognizes only scoped root returns and removes their three markers', () => {
  const result = readLoginProviderReturn(
    'https://fixture.example/?language=en&wecom_scope=tenant&wecom_flow=bind&wecom_result=ok#/tenant/profile',
  );
  expect(result).toEqual({
    cleanUrl: 'https://fixture.example/?language=en#/tenant/profile',
    returned: { flow: 'bind', result: 'ok', side: 'tenant' },
  });
});

it('cleans malformed or ambiguous returns without authorizing exchange', () => {
  expect(
    readLoginProviderReturn(
      'https://fixture.example/?wecom_scope=admin&wecom_scope=tenant&wecom_flow=login&wecom_result=ok',
    ),
  ).toEqual({ cleanUrl: 'https://fixture.example/', returned: null });
});

it('recognizes the configured failure state without a login credential', () => {
  expect(
    readLoginProviderReturn(
      'https://fixture.example/?wecom_scope=admin&wecom_flow=login&wecom_result=error',
    ).returned,
  ).toEqual({ flow: 'login', result: 'error', side: 'admin' });
});

it('accepts the official WeCom authorization origin and path only', () => {
  const official = 'https://login.work.weixin.qq.com/wwlogin/sso/login';
  expect(resolveWeComAuthorization(official)).toBe(official);
  expect(
    resolveWeComAuthorization(official.replace('https:', 'http:')),
  ).toBeUndefined();
  expect(
    resolveWeComAuthorization(official.replace('qq.com', 'qq.com.example')),
  ).toBeUndefined();
  expect(
    resolveWeComAuthorization(official.replace('/sso/login', '/unrelated')),
  ).toBeUndefined();
});
