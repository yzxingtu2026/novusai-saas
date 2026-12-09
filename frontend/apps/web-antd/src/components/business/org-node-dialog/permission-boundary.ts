import type { PermissionNode } from '#/api/admin/permission';

/** Keep allowed descendants visible even when their menu ancestor is absent. */
export function filterPermissionTree(
  nodes: PermissionNode[],
  allowedIds: Set<number>,
): PermissionNode[] {
  return nodes.flatMap((node) => {
    const children = filterPermissionTree(node.children ?? [], allowedIds);
    return allowedIds.has(node.id) ? [{ ...node, children }] : children;
  });
}

export function intersectPermissionIds(ids: number[], allowedIds: Set<number>) {
  return ids.filter((id) => allowedIds.has(id));
}

export function permissionTreeIds(nodes: PermissionNode[]): Set<number> {
  const ids = new Set<number>();
  for (const node of nodes) {
    ids.add(node.id);
    for (const childId of permissionTreeIds(node.children ?? []))
      ids.add(childId);
  }
  return ids;
}

export function requirePermissionIds(detail: { permissionIds?: number[] }) {
  if (!Array.isArray(detail.permissionIds)) {
    throw new TypeError('Organization permission detail is unavailable');
  }
  return new Set(detail.permissionIds);
}
