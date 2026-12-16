from types import SimpleNamespace

from app.rbac.services.permission_domains.presentation import PermissionPresentationDomain


def _permission(id: int, parent_id: int | None, sort_order: int):
    return SimpleNamespace(
        id=id,
        code=f"fixture:{id}",
        name=f"Permission {id}",
        description=None,
        type="menu",
        scope="admin",
        resource="fixture",
        action="read",
        parent_id=parent_id,
        sort_order=sort_order,
        icon=None,
        path=None,
        component=None,
        hidden=False,
    )


def test_common_tree_preserves_orphans_cycles_and_direct_grant_scope():
    permissions = [
        _permission(2, 1, 20),
        _permission(1, None, 10),
        _permission(3, 999, 5),
        _permission(4, 5, 30),
        _permission(5, 4, 40),
    ]

    tree = PermissionPresentationDomain._build_permission_tree(
        permissions, assignable_ids={2, 3, 4}
    )

    def flatten(nodes):
        return [node for item in nodes for node in [item, *flatten(item.children)]]

    nodes = flatten(tree)
    assert [node.id for node in nodes] == [3, 1, 2, 4, 5]
    assert {node.id: node.assignable for node in nodes} == {
        1: False,
        2: True,
        3: True,
        4: True,
        5: False,
    }
    assert tree[0].parent_id == 999
    assert tree[1].children[0].id == 2
    assert tree[2].children[0].id == 5
