// Test type: structural.
// Verifies tenant monitoring tables use a translation key loaded by tenant routes.
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

const currentDir = dirname(fileURLToPath(import.meta.url));
const pagesDir = resolve(currentDir, '../pages');

describe('tenant AI monitoring operation column locale', () => {
  it.each([
    'MonitoringCallLogsPageShell.vue',
    'MonitoringConversationsPageShell.vue',
  ])('uses shared operation text in %s', (fileName) => {
    const source = readFileSync(resolve(pagesDir, fileName), 'utf8');

    expect(source).toContain("title: $t('shared.common.operation')");
    expect(source).not.toContain("$t('admin.common.operation')");
  });
});
