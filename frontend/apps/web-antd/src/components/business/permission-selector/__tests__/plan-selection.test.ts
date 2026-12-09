// @vitest-environment happy-dom
import type { PermissionNode } from '../types';

import { describe, expect, it } from 'vitest';

import { getAllPlanExplicitIds, getPlanSelection } from '../plan-selection';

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
      operation(3, 1),
      {
        children: [operation(5, 4)],
        code: 'menu:4',
        id: 4,
        name: 'Nested menu',
        parentId: 1,
        sortOrder: 4,
        type: 'menu',
      },
    ],
    code: 'menu:1',
    id: 1,
    name: 'Menu',
    parentId: null,
    sortOrder: 1,
    type: 'menu',
  },
  operation(6, 999), // Assignable orphan remains a root in the catalog.
];

describe('tenant plan permission selection', () => {
  it('shows direct operations as inherited without adding IDs to the save list', () => {
    const state = getPlanSelection(permissions, [1]);
    expect([...state.inherited]).toEqual([2, 3]);
    expect([...state.effectiveIds]).toEqual([1, 2, 3]);
    expect(state.explicitIds).toEqual([1]);
    expect(state.selectedCount).toBe(3);
    expect(state.partialIds.has(4)).toBe(false);
    expect(state.isIndeterminate).toBe(true);
  });

  it('keeps an operation selected explicitly when its menu is not selected', () => {
    const state = getPlanSelection(permissions, [5, 6]);
    expect(state.inherited.size).toBe(0);
    expect(state.explicitIds).toEqual([5, 6]);
    expect([...state.partialIds]).toEqual([4, 1]);
    expect(state.selectedCount).toBe(2);
  });

  it('drops redundant explicit child IDs when their menu is selected', () => {
    const state = getPlanSelection(permissions, [2, 1, 5]);
    expect(state.explicitIds).toEqual([1, 5]);
    expect(state.selectedCount).toBe(4);
  });

  it('reports empty, partial, and complete catalog states and minimal select-all IDs', () => {
    expect(getPlanSelection(permissions, []).isIndeterminate).toBe(false);
    expect(getPlanSelection(permissions, []).isAllSelected).toBe(false);
    const allIds = getAllPlanExplicitIds(permissions);
    expect(allIds).toEqual([1, 4, 6]);
    const full = getPlanSelection(permissions, allIds);
    expect(full.isAllSelected).toBe(true);
    expect(full.isIndeterminate).toBe(false);
    expect(full.selectedCount).toBe(6);
  });
});
