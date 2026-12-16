import type { PermissionNode } from '#/api/admin/permission';

import { getAllPermissionIds } from '#/components/business/permission-selector';

/** Only direct, effective grants may be added. Existing grants stay editable. */
export function getUnavailablePermissionIds(
  nodes: PermissionNode[],
  parentIds: null | ReadonlySet<number>,
  existingIds: ReadonlySet<number>,
): number[] {
  const unavailable: number[] = [];
  function walk(items: PermissionNode[]) {
    for (const item of items) {
      if (
        !existingIds.has(item.id) &&
        (item.assignable === false || (parentIds && !parentIds.has(item.id)))
      ) {
        unavailable.push(item.id);
      }
      walk(item.children ?? []);
    }
  }
  walk(nodes);
  return unavailable;
}

export function getGrantablePermissionIds(
  nodes: PermissionNode[],
  parentIds: null | ReadonlySet<number>,
): Set<number> {
  const unavailable = new Set(
    getUnavailablePermissionIds(nodes, parentIds, new Set()),
  );
  return new Set(
    getAllPermissionIds(nodes).filter((id) => !unavailable.has(id)),
  );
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
