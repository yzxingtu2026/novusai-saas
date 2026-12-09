import type { PermissionNode } from './types';

/** A plan grants direct operation children of selected menus. IDs remain explicit. */
export function getPlanSelection(
  permissions: PermissionNode[],
  selectedIds: number[],
) {
  const selected = new Set(selectedIds);
  const inherited = new Set<number>();
  const allIds: number[] = [];
  const operationParent = new Map<number, number>();

  function visit(nodes: PermissionNode[]) {
    for (const node of nodes) {
      allIds.push(node.id);
      for (const child of node.children || []) {
        if (node.type === 'menu' && child.type === 'operation') {
          operationParent.set(child.id, node.id);
          if (selected.has(node.id)) inherited.add(child.id);
        }
      }
      visit(node.children || []);
    }
  }

  visit(permissions);
  const explicitIds = selectedIds.filter(
    (id) => !operationParent.has(id) || !selected.has(operationParent.get(id)!),
  );
  const effectiveIds = new Set([...explicitIds, ...inherited]);
  const partialIds = new Set<number>();

  function findPartial(node: PermissionNode): boolean {
    const childGranted = (node.children || []).map(findPartial).some(Boolean);
    if (childGranted && !effectiveIds.has(node.id)) partialIds.add(node.id);
    return childGranted || effectiveIds.has(node.id);
  }

  for (const node of permissions) findPartial(node);

  return {
    allIds,
    effectiveIds,
    explicitIds,
    inherited,
    isAllSelected:
      allIds.length > 0 && allIds.every((id) => effectiveIds.has(id)),
    isIndeterminate:
      allIds.some((id) => effectiveIds.has(id)) &&
      allIds.some((id) => !effectiveIds.has(id)),
    partialIds,
    selectedCount: allIds.filter((id) => effectiveIds.has(id)).length,
  };
}

/** Full catalog, with direct operations represented by their selected menu. */
export function getAllPlanExplicitIds(permissions: PermissionNode[]): number[] {
  const ids: number[] = [];
  function visit(nodes: PermissionNode[], selectedMenuId?: number) {
    for (const node of nodes) {
      if (!(selectedMenuId && node.type === 'operation')) ids.push(node.id);
      visit(node.children || [], node.type === 'menu' ? node.id : undefined);
    }
  }
  visit(permissions);
  return ids;
}
