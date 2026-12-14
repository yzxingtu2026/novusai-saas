import { $t } from '#/locales';

// Kodo may spend 90s verifying bytes before it confirms the origin.
export const FILE_PREFLIGHT_TIMEOUT_MS = 120_000;

/** Only an explicit miss may start a second, potentially large request. */
export function checkedPreflight<T extends { id: number }>(
  result: { attachment?: null | T; exists: boolean },
  signal?: AbortSignal,
): T | undefined {
  signal?.throwIfAborted();
  if (result?.exists === false && !result.attachment) return;
  const item = result?.attachment;
  if (
    result?.exists === true &&
    item &&
    Number.isSafeInteger(item.id) &&
    item.id > 0
  ) {
    return item;
  }
  throw new Error($t('common.requestFailed'));
}
