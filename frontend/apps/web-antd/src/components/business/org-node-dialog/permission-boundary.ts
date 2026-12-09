import type { PermissionNode } from '#/api/admin/permission';

/** Keep allowed descendants visible even when their menu ancestor is absent. */
export function filterPermissionTree(
  nodes: PermissionNode[],
  allowedIds: ReadonlySet<number>,
): PermissionNode[] {
  return nodes.flatMap((node) => {
    const children = filterPermissionTree(node.children ?? [], allowedIds);
    return allowedIds.has(node.id) ? [{ ...node, children }] : children;
  });
}

export function requirePermissionIds(
  detail: null | { id: number; permissionIds?: number[] },
  nodeId: number,
) {
  if (
    detail?.id !== nodeId ||
    !Array.isArray(detail.permissionIds) ||
    detail.permissionIds.some((id) => !Number.isInteger(id) || id <= 0)
  ) {
    throw new TypeError('Organization permission detail is unavailable');
  }
  return new Set(detail.permissionIds);
}
