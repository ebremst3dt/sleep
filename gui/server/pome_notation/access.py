"""The roles that stand for access to a schema or a catalog: see shared.schema_roles. The
notation has -r, -rw and -c for being a member of one."""

from __future__ import annotations
from collections.abc import Collection
from dataclasses import replace
from shared.postgres.role import Role, RoleName
from shared.role_names import RoleType

READ, WRITE, CREATE = f"_{RoleType.READ}", f"_{RoleType.WRITE}", "_create"


def access_roles(roles: Collection[Role]) -> frozenset[RoleName]:
    by_name = {role.name: role for role in roles}
    found: set[RoleName] = set()
    for role in roles:
        if role.login:
            continue
        if role.name.endswith(CREATE):
            found.add(role.name)
        write = by_name.get(RoleName(role.name.removesuffix(READ) + WRITE))
        if role.name.endswith(READ) and write and role.name in write.member_of:
            found.update((role.name, write.name))
    return frozenset(found)


def plain_access_role(role: Role) -> Role:
    """An access role as schema_roles makes it. What the app does not edit is kept."""
    read = RoleName(role.name.removesuffix(WRITE) + READ)
    return replace(
        role,
        member_of=(read,) if role.name.endswith(WRITE) else (),
        member_until={},
        create_catalog=False,
        unlimited_connections=True,
        connection_limit=None,
        valid_until=None,
        comment=None,
    )
