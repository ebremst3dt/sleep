from __future__ import annotations
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
import logging
from logs import Colour, coloured
from postgres.cluster import ClusterDeclaration
from postgres.role import RoleAttribute, RoleName
from reconciling.change import (
    AddMembership,
    AlterRole,
    Change,
    CommentOnRole,
    CreateRole,
    DropRole,
    CreateSchema,
    GrantPrivileges,
    LockOutRole,
    RemoveMembership,
    RevokePrivileges,
    SetRoleSettings,
)
from reconciling.planning.memberships import (
    plan_membership_additions,
    plan_membership_removals,
)
from reconciling.planning.privileges import plan_catalog, table_creators
from reconciling.planning.roles import (
    plan_role_alterations,
    plan_role_comments,
    plan_role_creations,
    plan_role_drops,
    plan_role_lock_outs,
    plan_role_settings,
    undroppable_roles,
)
from reconciling.state import ClusterState

logger = logging.getLogger(__name__)


_ADDITIONS = (CreateRole, AddMembership, CreateSchema, GrantPrivileges)
_REMOVALS = (RevokePrivileges, LockOutRole, RemoveMembership, DropRole)


class ChangeKind(StrEnum):
    """No PostgreSQL equivalent: what a change does to the cluster. The value is what
    the change starts with in a plan's text."""

    ADD = "+"  # CREATE and GRANT
    REMOVE = "-"  # REVOKE, DROP and ALTER ROLE ... NOLOGIN
    ALTER = "~"  # ALTER and COMMENT, for a role that stays


def change_kind(change: Change) -> ChangeKind:
    if isinstance(change, _ADDITIONS):
        return ChangeKind.ADD
    if isinstance(change, _REMOVALS):
        return ChangeKind.REMOVE
    return ChangeKind.ALTER


def is_in_catalog(change: Change) -> bool:
    """Whether the change is to a catalog, and not to the cluster's roles and
    memberships."""
    return isinstance(change, CreateSchema | GrantPrivileges | RevokePrivileges)


_CHANGE_COLOUR = {
    ChangeKind.ADD: Colour.GREEN,
    ChangeKind.REMOVE: Colour.RED,
    ChangeKind.ALTER: Colour.LIGHT_GREEN,
}


@dataclass(frozen=True)
class PlanWarning:
    """No PostgreSQL equivalent: something a plan skipped or left in place."""

    message: str  # what was skipped or left alone, and why
    # The catalog it is about. None = it is about the cluster's roles or memberships.
    catalog: str | None = None

    def __str__(self) -> str:
        return self.message


@dataclass(frozen=True)
class OrphanedRole:
    """No PostgreSQL equivalent: a role that is not declared and cannot be dropped,
    because it still owns objects. Someone has to reassign or drop those."""

    name: RoleName  # rolname
    # pg_shdepend: what it owns, as its type and its name with the schema, such as
    # "table raw.orders". See ClusterState.owned_objects.
    owned_objects: tuple[str, ...]


@dataclass(frozen=True)
class Plan:
    """No PostgreSQL equivalent: the changes that take the cluster from the state that
    was read to what is declared. The fields are in the order the changes have to
    run in: additions first, removals last.

    A warning says what was skipped or left in place. None of them stops the plan.
    These are all there are:

    Not compared or not planned:
    - the connection is to catalog X, so the grants in catalog Y were not planned
    - schema X does not exist yet, so its grants were not planned (not with the
      config's create_schemas, which creates it)

    An undeclared role that cannot be dropped. With remove_undeclared it is locked:
    it loses LOGIN and its memberships.
    - role X holds privileges in another catalog, locked ("not dropped" with
      remove_undeclared=False)

    An undeclared role that owns objects cannot be dropped either, and is locked the
    same way. It is not a warning: it is in orphaned_roles, with what it owns.

    Found and not removed, only with remove_undeclared=False:
    - role X is in the cluster, which is not declared
    - X is a member of Y, which is not declared
    - X has SELECT on all tables in schema Y, which is not declared
    """

    # Where the cluster that the plan is for was reached: see ClusterState.
    host: str
    port: int
    catalog: str  # current_database(): the catalog the grants and revokes are in
    create_roles: tuple[CreateRole, ...]  # CREATE ROLE
    alter_roles: tuple[AlterRole, ...]  # ALTER ROLE
    comment_on_roles: tuple[CommentOnRole, ...]  # COMMENT ON ROLE
    set_role_settings: tuple[SetRoleSettings, ...]  # ALTER ROLE ... SET
    add_memberships: tuple[AddMembership, ...]  # GRANT role TO role
    # CREATE SCHEMA: only with the config's create_schemas. After the roles, so that
    # the owner exists, and before the grants on the schema.
    create_schemas: tuple[CreateSchema, ...]
    grants: tuple[GrantPrivileges, ...]  # GRANT privileges
    revokes: tuple[RevokePrivileges, ...]  # REVOKE privileges
    # ALTER ROLE ... NOLOGIN, for an undeclared role that cannot be dropped
    lock_out_roles: tuple[LockOutRole, ...]
    remove_memberships: tuple[RemoveMembership, ...]  # REVOKE role FROM role
    drop_roles: tuple[DropRole, ...]  # DROP ROLE
    # Undeclared roles that still own objects, for someone to decide about.
    orphaned_roles: tuple[OrphanedRole, ...]
    warnings: tuple[PlanWarning, ...]

    @classmethod
    def make(
        cls,
        declaration: ClusterDeclaration,
        state: ClusterState,
        remove_undeclared: bool = True,
    ) -> Plan:
        """Compares what the cluster declares with the state that was read. Needs no
        connection.

        With remove_undeclared, what is in the cluster under this environment's role
        prefix but not declared is taken away: roles are dropped, memberships and
        privileges revoked. Without it the plan only adds, and reports those as warnings.

        Raises if the plan could not work, such as a role that is a member of a role
        which is neither declared nor in the cluster, a state that was read for another
        environment than the cluster's, or a state that was read in a catalog which is
        not declared while privileges are.
        """
        # From here on a membership that has ended is one that is not declared.
        now = datetime.now(UTC)
        declaration = replace(
            declaration,
            roles=tuple(
                role.without_ended_memberships(now=now) for role in declaration.roles
            ),
        )
        prefix = declaration.role_names.prefix
        if state.prefix != prefix:
            raise ValueError(
                f"the state was read for roles that start with {state.prefix!r}, "
                f"but the cluster declares roles that start with {prefix!r}"
            )
        declared_catalogs = [catalog.name for catalog in declaration.catalogs]
        declares_privileges = any(
            catalog.grants or catalog.schemas for catalog in declaration.catalogs
        )
        # With the connected catalog declared, the other catalogs are only skipped: each
        # is reconciled over its own connection. With it not declared, no privilege
        # would be planned at all, which is most likely the wrong connection.
        if declares_privileges and state.catalog not in declared_catalogs:
            raise ValueError(
                f"the state was read in catalog {state.catalog!r}, which is not one of "
                f"the declared catalogs: {', '.join(declared_catalogs)}"
            )
        logger.debug(
            "planning %d declared role(s) against %d role(s) in the cluster, "
            "remove_undeclared=%s",
            len(declaration.roles),
            len(state.roles),
            remove_undeclared,
        )
        _require_roles_exist(declaration=declaration, state=state)

        drop_roles = plan_role_drops(declaration=declaration, state=state)
        lock_out_roles = plan_role_lock_outs(declaration=declaration, state=state)
        remove_memberships = plan_membership_removals(
            declaration=declaration, state=state
        )
        create_schemas: list[CreateSchema] = []
        grants: list[GrantPrivileges] = []
        revokes: list[RevokePrivileges] = []
        for catalog in declaration.catalogs:
            in_catalog = plan_catalog(
                catalog=catalog,
                state=state,
                create_schemas=declaration.config.create_schemas,
            )
            for change in in_catalog:
                if isinstance(change, CreateSchema):
                    create_schemas.append(change)
                elif isinstance(change, GrantPrivileges):
                    grants.append(change)
                else:
                    revokes.append(change)
        warnings = _skipped(
            declaration=declaration, state=state, remove_undeclared=remove_undeclared
        )
        if not remove_undeclared:
            # Nothing is taken away: each removal becomes a warning that says what was
            # found.
            for removal in (*remove_memberships, *revokes, *drop_roles):
                is_revoke = isinstance(removal, RevokePrivileges)
                warnings.append(
                    PlanWarning(
                        message=f"{_found(removal=removal)}, which is not declared",
                        catalog=state.catalog if is_revoke else None,
                    )
                )
            remove_memberships, revokes, drop_roles, lock_out_roles = [], [], [], []
        orphaned_roles = [
            OrphanedRole(name=name, owned_objects=state.owned_objects[name])
            for name in undroppable_roles(declaration=declaration, state=state)
            if name in state.owned_objects
        ]
        for orphaned in orphaned_roles:
            logger.warning(
                "orphaned role %s owns %d object(s)",
                orphaned.name,
                len(orphaned.owned_objects),
                extra={"orphaned": True},
            )
        for warning in warnings:
            logger.warning(warning.message)

        plan = cls(
            host=state.host,
            port=state.port,
            catalog=state.catalog,
            create_roles=tuple(
                plan_role_creations(declaration=declaration, state=state)
            ),
            alter_roles=tuple(
                plan_role_alterations(declaration=declaration, state=state)
            ),
            comment_on_roles=tuple(
                plan_role_comments(declaration=declaration, state=state)
            ),
            set_role_settings=tuple(
                plan_role_settings(declaration=declaration, state=state)
            ),
            add_memberships=tuple(
                plan_membership_additions(declaration=declaration, state=state)
            ),
            create_schemas=tuple(create_schemas),
            grants=tuple(grants),
            revokes=tuple(revokes),
            lock_out_roles=tuple(lock_out_roles),
            remove_memberships=tuple(remove_memberships),
            drop_roles=tuple(drop_roles),
            orphaned_roles=tuple(orphaned_roles),
            warnings=tuple(warnings),
        )
        for change in plan.changes:
            logger.debug("planned: %s", change.description)
        passwords_set = sum(
            RoleAttribute.HASHED_PASSWORD in change.changed_attributes
            for change in plan.alter_roles
        )
        if passwords_set:
            logger.info(
                "%d password(s) set again, not compared",
                passwords_set,
            )
        logger.info(
            "planned %d change(s) with %d warning(s)",
            len(plan.changes),
            len(plan.warnings),
        )
        return plan

    @property
    def changes(self) -> tuple[Change, ...]:
        """Every change, in the order they have to run in."""
        return (
            *self.create_roles,
            *self.alter_roles,
            *self.comment_on_roles,
            *self.set_role_settings,
            *self.add_memberships,
            *self.create_schemas,
            *self.grants,
            *self.revokes,
            *self.lock_out_roles,
            *self.remove_memberships,
            *self.drop_roles,
        )

    def __str__(self) -> str:
        return self.text()

    def text(self, colour: bool = False) -> str:
        """One section for the cluster, with the changes to roles and memberships,
        and indented under it one for each catalog, with the schemas, grants and
        revokes in it. The sections do
        not say the order the changes run in, which is that of changes: the
        cluster's removals run after the catalog's changes.

        A change starts with + when it adds something, with - when it takes
        something away, and with ~ when it changes a role that stays. An orphaned
        role starts with !, where it is locked, and has what it owns under it.

        With colour, for a terminal: the cluster's heading is blue and a catalog's
        light blue, what is added is green, a change to a role that stays is light
        green, what is taken away is red, a warning is yellow and an orphaned role
        is pink.
        """
        in_cluster: list[str] = []
        in_catalogs: dict[str, list[str]] = {self.catalog: []}
        orphaned_by_name = {orphaned.name: orphaned for orphaned in self.orphaned_roles}
        for change in self.changes:
            if isinstance(change, LockOutRole) and change.name in orphaned_by_name:
                orphaned = orphaned_by_name.pop(RoleName(change.name))
                in_cluster += _orphaned_rows(
                    heading=change.description, orphaned=orphaned, colour=colour
                )
                continue
            in_catalog = is_in_catalog(change=change)
            indent = "    " if in_catalog else "  "
            kind = change_kind(change=change)
            line = f"{indent}{kind} {change.description}"
            line = coloured(text=line, colour=_CHANGE_COLOUR[kind]) if colour else line
            if in_catalog:
                in_catalogs[self.catalog].append(line)
            else:
                in_cluster.append(line)
        # The orphaned roles that are not locked by this plan.
        for orphaned in orphaned_by_name.values():
            heading = f"orphaned role {orphaned.name}"
            in_cluster += _orphaned_rows(
                heading=heading, orphaned=orphaned, colour=colour
            )
        for warning in self.warnings:
            indent = "  " if warning.catalog is None else "    "
            line = f"{indent}Warning: {warning.message}"
            line = coloured(text=line, colour=Colour.YELLOW) if colour else line
            if warning.catalog is None:
                in_cluster.append(line)
                continue
            if warning.catalog not in in_catalogs:
                in_catalogs[warning.catalog] = []
            in_catalogs[warning.catalog].append(line)
        if not self.changes and not self.warnings and not self.orphaned_roles:
            in_cluster = ["  Nothing to do."]

        # A host that is a directory is that of a socket on this machine.
        host = "localhost" if self.host.startswith("/") else self.host
        cluster_heading = f"Cluster {host}:{self.port}"
        if colour:
            cluster_heading = coloured(text=cluster_heading, colour=Colour.BLUE)
        lines = [cluster_heading, *in_cluster]
        for catalog, rows in in_catalogs.items():
            if not rows:
                continue
            catalog_heading = f"  Catalog {catalog}"
            if colour:
                catalog_heading = coloured(
                    text=catalog_heading, colour=Colour.LIGHT_BLUE
                )
            lines += ["", catalog_heading, *rows]
        return "\n".join(lines)


def _orphaned_rows(heading: str, orphaned: OrphanedRole, colour: bool) -> list[str]:
    rows = [f"  ! {heading}"]
    rows += [f"      {owned}" for owned in orphaned.owned_objects]
    return [coloured(text=row, colour=Colour.PINK) for row in rows] if colour else rows


def _found(removal: RemoveMembership | RevokePrivileges | DropRole) -> str:
    """What is in the cluster that the removal would take away."""
    if isinstance(removal, RemoveMembership):
        return f"{removal.member} is a member of {removal.parent}"
    if isinstance(removal, DropRole):
        return f"role {removal.name} is in the cluster"
    return f"{removal.grant.grantee} has {removal.privilege_names} on {removal.target}"


def _skipped(
    declaration: ClusterDeclaration, state: ClusterState, remove_undeclared: bool
) -> list[PlanWarning]:
    """A warning for each thing the planning functions leave out: an undeclared role
    that cannot be dropped for what it holds in another catalog, the grants of a catalog other than the connected one,
    and the grants of a schema that does not exist yet and is not created."""
    outcome = "locked" if remove_undeclared else "not dropped"
    warnings: list[PlanWarning] = []
    for name in undroppable_roles(declaration=declaration, state=state):
        # One that owns objects is not a warning: it is in the plan's orphaned_roles.
        if name not in state.owned_objects:
            warnings.append(
                PlanWarning(
                    message=f"role {name} holds privileges in another catalog, {outcome}"
                )
            )
    for catalog in declaration.catalogs:
        if catalog.name != state.catalog:
            if catalog.grants or catalog.schemas:
                warnings.append(
                    PlanWarning(
                        message=f"the connection is to catalog {state.catalog}, so the "
                        f"grants in catalog {catalog.name} were not planned",
                        catalog=catalog.name,
                    )
                )
            continue
        if declaration.config.create_schemas:
            continue
        for schema in catalog.schemas:
            if schema.name not in state.schemas:
                warnings.append(
                    PlanWarning(
                        message=f"schema {schema.name} does not exist yet, so its grants "
                        "were not planned",
                        catalog=catalog.name,
                    )
                )
    return warnings


def _require_roles_exist(declaration: ClusterDeclaration, state: ClusterState) -> None:
    """Raises with every missing role at once, not only the first."""
    known = (
        {role.name for role in declaration.roles} | set(state.roles) | state.other_roles
    )
    errors: list[str] = []
    for role in declaration.roles:
        for parent in role.member_of:
            if parent not in known:
                errors.append(
                    f"{role.name} is a member of {parent}, which is neither "
                    "declared nor in the cluster"
                )
    for catalog in declaration.catalogs:
        # Only the schemas that are planned: see plan_catalog.
        if catalog.name != state.catalog:
            continue
        for schema in catalog.schemas:
            is_planned = (
                schema.name in state.schemas or declaration.config.create_schemas
            )
            if not is_planned:
                continue
            for creator in table_creators(declared=schema, state=state):
                if creator not in known:
                    errors.append(
                        f"{creator} is a table creator for schema {schema.name}, "
                        "but is neither declared nor in the cluster"
                    )
    if errors:
        for error in errors:
            logger.error(error)
        raise ValueError("the plan cannot work: " + "; ".join(sorted(errors)))
