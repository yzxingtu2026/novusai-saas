from types import SimpleNamespace

from app.rbac.services.permission_domains.presentation import PermissionPresentationDomain


def _permission(id: int, parent_id: int | None, type: str, sort_order: int):
    return SimpleNamespace(
        id=id,
        code=f"fixture:{id}",
        name=f"Permission {id}",
        type=type,
        resource=None,
        parent_id=parent_id,
        sort_order=sort_order,
    )


def test_plan_tree_keeps_type_order_relationships_and_assignable_orphans():
    permissions = [
        _permission(3, 1, "operation", 20),
        _permission(4, 999, "operation", 5),
        _permission(1, None, "menu", 10),
        _permission(2, 1, "operation", 10),
    ]

    tree = PermissionPresentationDomain.build_simple_permission_tree(permissions)

    assert [node.id for node in tree] == [4, 1]
    assert tree[0].parent_id == 999
    assert tree[0].type == "operation"
    assert [(child.id, child.sort_order, child.type) for child in tree[1].children] == [
        (2, 10, "operation"),
        (3, 20, "operation"),
    ]
