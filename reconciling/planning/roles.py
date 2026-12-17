from __future__ import annotations
from collections.abc import Collection
from postgres.catalog import Catalog
import logging
from postgres.cluster import ClusterRoleDeclaration
from postgres.role import Role, RoleAttribute, RoleName
from reconciling.change import (
    AlterRole,
    CommentOnRole,
    CreateRole,
    LockOutRole,
    SetRoleSettings,
)
from reconciling.state import ClusterState

logger = logging.getLogger(__name__)


def plan_role_creations(
    cluster_role_declaration: ClusterRoleDeclaration,
    cluster_state: ClusterState,
) -> list[CreateRole]:
    return [
        CreateRole(role=role)
        for role in cluster_role_declaration.roles_in_creation_order()
        if role.name not in cluster_state.roles
    ]


def plan_role_alterations(
    cluster_role_declaration: ClusterRoleDeclaration,
    cluster_state: ClusterState,
) -> list[AlterRole]:
    changes: list[AlterRole] = []
    for role in cluster_role_declaration.roles_in_creation_order():
        existing_role = cluster_state.roles.get(role.name)
        if existing_role is None:
            continue
        changed = _changed_attributes(role=role, existing_role=existing_role)
        if role.hashed_password is not None:
            # Never compared, so set again every time: see AlterRole.
            changed.append(RoleAttribute.HASHED_PASSWORD)
        if not changed:
            logger.debug("role %s exists and matches", role.name)
            continue
        changes.append(AlterRole(role=role, changed_attributes=tuple(changed)))
    return changes


def plan_role_comments(
    cluster_role_declaration: ClusterRoleDeclaration,
    cluster_state: ClusterState,
) -> list[CommentOnRole]:
    """Only with compare_role_comments, and only for a role that declares a
    comment: one without keeps the comment it has."""
    if not cluster_role_declaration.config.compare_role_comments:
        return []
    changes: list[CommentOnRole] = []
    for role in cluster_role_declaration.roles_in_creation_order():
        existing_role = cluster_state.roles.get(role.name)
        if existing_role is None or role.comment is None:
            continue
        if role.comment == existing_role.comment:
            logger.debug("role %s has the declared comment", role.name)
            continue
        changes.append(CommentOnRole(role=role))
    return changes


def plan_role_settings(
    cluster_role_declaration: ClusterRoleDeclaration,
    cluster_state: ClusterState,
) -> list[SetRoleSettings]:
    """Only with compare_role_settings. A setting the role has and that is not
    declared is left as it is."""
    if not cluster_role_declaration.config.compare_role_settings:
        return []
    changes: list[SetRoleSettings] = []
    for role in cluster_role_declaration.roles_in_creation_order():
        existing_role = cluster_state.roles.get(role.name)
        if existing_role is None:
            continue
        stored = {name.lower(): value for name, value in existing_role.config.items()}
        differing = tuple(
            name
            for name, value in role.config.items()
            if stored.get(name.lower()) != _stored_setting(value=value)
        )
        if not differing:
            logger.debug("role %s has the declared settings", role.name)
            continue
        changes.append(SetRoleSettings(role=role, names=differing))
    return changes


def undeclared_roles(
    cluster_role_declaration: ClusterRoleDeclaration,
    cluster_state: ClusterState,
) -> list[RoleName]:
    """The roles that are in the cluster and not declared."""
    declared = {role.name for role in cluster_role_declaration.roles}
    return [name for name in sorted(cluster_state.roles) if name not in declared]


def plan_role_lock_outs(
    cluster_role_declaration: ClusterRoleDeclaration,
    cluster_state: ClusterState,
) -> list[LockOutRole]:
    """Every undeclared role that can log in. Their memberships are taken away by
    plan_membership_removals."""
    return [
        LockOutRole(name=name)
        for name in undeclared_roles(
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
        )
        if cluster_state.roles[name].login
    ]


def _stored_setting(value: str | tuple[str, ...]) -> str:
    """The text rolconfig holds for a declared setting. A list is stored with a comma
    and a space between its values. PostgreSQL can quote a value on its way in, and
    then this does not match: the setting is set again, which changes nothing."""
    return value if isinstance(value, str) else ", ".join(value)


def _changed_attributes(role: Role, existing_role: Role) -> list[RoleAttribute]:
    """The attributes whose declared value differs from the existing role's. Never
    the password, which cannot be read."""
    wanted_until, existing_until = role.valid_until, existing_role.valid_until
    same_until = (wanted_until is None and existing_until is None) or (
        wanted_until is not None
        and existing_until is not None
        and abs(wanted_until.timestamp() - existing_until.timestamp()) < 1
    )
    differs = {
        RoleAttribute.SUPERUSER: role.superuser != existing_role.superuser,
        RoleAttribute.INHERIT: role.inherit != existing_role.inherit,
        RoleAttribute.CREATE_ROLE: role.create_role != existing_role.create_role,
        RoleAttribute.CREATE_CATALOG: role.create_catalog
        != existing_role.create_catalog,
        RoleAttribute.LOGIN: role.login != existing_role.login,
        RoleAttribute.REPLICATION: role.replication != existing_role.replication,
        RoleAttribute.BYPASS_RLS: role.bypass_rls != existing_role.bypass_rls,
        RoleAttribute.CONNECTION_LIMIT: role.postgres_connection_limit()
        != existing_role.postgres_connection_limit(),
        RoleAttribute.VALID_UNTIL: not same_until,
    }
    return [attribute for attribute, changed in differs.items() if changed]


def catalogs_to_clear(
    cluster_role_declaration: ClusterRoleDeclaration,
    cluster_state: ClusterState,
    catalogs: Collection[Catalog],
) -> list[str]:
    """Those of the catalogs that a role which is not declared owns something or holds a
    privilege in."""
    used = {
        catalog
        for name in undeclared_roles(
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
        )
        for catalog in cluster_state.catalogs_used.get(name, ())
    }
    return [catalog.name for catalog in catalogs if catalog.name in used]
