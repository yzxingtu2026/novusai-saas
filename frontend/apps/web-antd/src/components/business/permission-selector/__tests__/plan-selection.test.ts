// Test type: behavioral
import type { PermissionNode } from '../types';

import { describe, expect, it } from 'vitest';

import { getMenuGrantedOperationIds } from '../plan-selection';

const operation = (id: number, parentId: number): PermissionNode => ({
  code: `operation:${id}`,
  id,
  name: `Operation ${id}`,
  parentId,
  sortOrder: id,
  type: 'operation',
});
const permissions: PermissionNode[] = [
  {
    children: [
      operation(2, 1),
      {
        children: [operation(4, 3)],
        code: 'menu:3',
        id: 3,
        name: 'Nested menu',
        parentId: 1,
        sortOrder: 3,
        type: 'menu',
      },
      operation(5, 999),
    ],
    code: 'menu:1',
    id: 1,
    name: 'Menu',
    parentId: null,
    sortOrder: 1,
    type: 'menu',
  },
];

describe('plan menu operation grants', () => {
  it('grants only direct operations with a matching parent', () => {
    const ids = new Set([1]);
    expect([...getMenuGrantedOperationIds(permissions, ids)]).toEqual([2]);
    expect([...ids]).toEqual([1]);
  });

  it('resolves nested menus separately without discarding explicit operation IDs', () => {
    const ids = new Set([1, 2, 3, 5]);
    expect([...getMenuGrantedOperationIds(permissions, ids)]).toEqual([2, 4]);
    expect([...ids]).toEqual([1, 2, 3, 5]);
  });

  it('grants no extra operation from an operation-only selection', () => {
    expect([...getMenuGrantedOperationIds(permissions, new Set([2]))]).toEqual(
      [],
    );
  });
});
