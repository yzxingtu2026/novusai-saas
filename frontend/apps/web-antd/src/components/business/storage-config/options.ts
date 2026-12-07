const STORAGE_SECRET_MASK = '****';

export function splitStorageOptions(options?: Record<string, unknown>) {
  const editable: Record<string, unknown> = {};
  const storedCredentialKeys: string[] = [];

  for (const [key, value] of Object.entries(options ?? {})) {
    if (value === STORAGE_SECRET_MASK) {
      storedCredentialKeys.push(key);
    } else if (
      typeof value === 'boolean' ||
      typeof value === 'number' ||
      typeof value === 'string'
    ) {
      editable[key] = value;
    }
  }

  return { editable, storedCredentialKeys };
}
