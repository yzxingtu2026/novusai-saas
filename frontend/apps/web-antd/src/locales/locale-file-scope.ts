export type LocaleScope =
  | 'admin'
  | 'admin-auth'
  | 'base'
  | 'public'
  | 'tenant'
  | 'tenant-auth'
  | 'tenant-impersonate'
  | 'user'
  | 'user-auth';

function matchesLocaleScope(path: string, scope: LocaleScope): boolean {
  const filePath = path
    .replace(/^\.\/langs\/[^/]+\//, '')
    .replace(/\.json$/, '');
  const isEndpointFile = (endpoint: 'admin' | 'tenant' | 'user') =>
    filePath.startsWith(`${endpoint}/`);

  switch (scope) {
    case 'admin': {
      return isEndpointFile('admin');
    }
    case 'admin-auth': {
      return filePath === 'admin/auth';
    }
    case 'base': {
      return (
        filePath.startsWith('shared/') ||
        (!filePath.includes('/') && filePath !== 'public')
      );
    }
    case 'public': {
      return filePath === 'public' || filePath.startsWith('public/');
    }
    case 'tenant': {
      return isEndpointFile('tenant') && filePath !== 'tenant/impersonate';
    }
    case 'tenant-auth': {
      return filePath === 'tenant/auth';
    }
    case 'tenant-impersonate': {
      return filePath === 'tenant/auth' || filePath === 'tenant/impersonate';
    }
    case 'user': {
      return isEndpointFile('user');
    }
    case 'user-auth': {
      return filePath === 'user/auth';
    }
  }
}

export function selectLocaleModules(
  modules: Record<string, () => Promise<unknown>>,
  scope: LocaleScope,
): Record<string, () => Promise<unknown>> {
  return Object.fromEntries(
    Object.entries(modules).filter(([path]) => matchesLocaleScope(path, scope)),
  );
}
