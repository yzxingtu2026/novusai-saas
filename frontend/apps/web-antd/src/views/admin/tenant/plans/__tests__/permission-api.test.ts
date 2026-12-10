// Test type: behavioral
import { describe, expect, it, vi } from 'vitest';

import { getAvailablePermissionsApi } from '#/api/admin/plan';

const request = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('#/utils/request', () => ({ requestClient: request }));

describe('plan permission API projection', () => {
  it('keeps backend permission type, order, and parent ID', async () => {
    request.get.mockResolvedValueOnce([
      {
        children: [
          {
            code: 'operation:2',
            id: 2,
            name: 'Configure',
            parent_id: 1,
            sort_order: 20,
            type: 'operation',
          },
        ],
        code: 'menu:1',
        id: 1,
        name: 'Settings',
        parent_id: null,
        sort_order: 10,
        type: 'menu',
      },
    ]);

    expect(await getAvailablePermissionsApi()).toEqual([
      expect.objectContaining({
        parentId: null,
        sortOrder: 10,
        type: 'menu',
        children: [
          expect.objectContaining({
            parentId: 1,
            sortOrder: 20,
            type: 'operation',
          }),
        ],
      }),
    ]);
  });
});
