"""Ways to look at a cluster. Nothing here is needed to build statements."""

from __future__ import annotations
from collections.abc import Collection
from api.cluster import ClusterDeclaration
from shared.postgres.role import RoleName
from shared.role_names import RoleNames, RoleType


def access_tree(declaration: ClusterDeclaration, role: RoleName) -> str:
    """The role and, nested under it, every role it is a member of. Roles it is
    only an admin of are listed too, marked as giving it no access."""
    by_name = {each.name: each for each in declaration.roles}
    if role not in by_name:
        raise ValueError(f"unknown role {role!r}")

    def label(name: RoleName) -> str:
        login = name in by_name and by_name[name].login
        return f"{name} (login)" if login else name

    def lines(name: RoleName, prefix: str) -> list[str]:
        known = by_name.get(name)
        parents = known.member_of if known is not None else ()
        administered = declaration.membership_admins.get(name, ())
        entries = [(parent, True) for parent in parents]
        entries += [(other, False) for other in administered]
        result: list[str] = []
        for index, (other, is_member) in enumerate(entries):
            last = index == len(entries) - 1
            branch = "└── " if last else "├── "
            if is_member:
                result.append(f"{prefix}{branch}{label(name=other)}")
                result += lines(
                    name=other, prefix=prefix + ("    " if last else "│   ")
                )
            else:
                result.append(f"{prefix}{branch}may grant {other} (no access)")
        return result

    return "\n".join([label(name=role), *lines(name=role, prefix="")])


def highest_role_type(
    names: RoleNames, roles: Collection[RoleName], catalog: str, schema: str
) -> RoleType | None:
    """The highest of the schema's roles found in roles, if any."""
    for role_type in reversed(RoleType):
        if names.schema(catalog=catalog, schema=schema, role_type=role_type) in roles:
            return role_type
    return None
