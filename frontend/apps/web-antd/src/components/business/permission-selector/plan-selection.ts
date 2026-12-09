import type { PermissionNode } from './types';

/** Return the direct operations granted by the selected plan menus. */
export function getMenuGrantedOperationIds(
  permissions: PermissionNode[],
  selected: ReadonlySet<number>,
): Set<number> {
  const inherited = new Set<number>();

  function visit(nodes: PermissionNode[]) {
    for (const node of nodes) {
      const children = node.children ?? [];
      if (node.type === 'menu' && selected.has(node.id)) {
        for (const child of children) {
          if (child.type === 'operation' && child.parentId === node.id) {
            inherited.add(child.id);
          }
        }
      }
      visit(children);
    }
  }

  visit(permissions);
  return inherited;
}
