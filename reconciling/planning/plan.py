from __future__ import annotations
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
import logging
import psycopg
from postgres.catalog import Catalog
from postgres.cluster import RoleDeclaration
from postgres.role import RoleAttribute, RoleName
from reconciling.apply import apply_changes
from reconciling.change import (
    AddMembership,
    AlterRole,
    Change,
    CreateRole,
    DropRole,
    CreateSchema,
    GrantPrivileges,
    LockOutRole,
    RemoveMembership,
    RevokePrivileges,
    TakeBackPrivileges,
)
from reconciling.planning.memberships import (
    plan_membership_additions,
    plan_membership_removals,
)
from reconciling.planning.privileges import plan_privileges, table_creators
from reconciling.planning.roles import (
    plan_role_alterations,
    plan_role_comments,
    plan_role_creations,
    plan_role_lock_outs,
    plan_role_settings,
    undeclared_roles,
)
from reconciling.state import ClusterState

logger = logging.getLogger(__name__)


_ADDITIONS = (CreateRole, AddMembership, CreateSchema, GrantPrivileges)
_REMOVALS = (
    RevokePrivileges,
    TakeBackPrivileges,
    LockOutRole,
    RemoveMembership,
    DropRole,
)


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
    """No PostgreSQL equivalent: the changes of one step towards what is declared. The
    steps of a cluster are for_roles, then for_catalog in each declared catalog, then
    for_cleanup.

    A warning says what was skipped or left in place. None of them stops the plan.
    With remove_undeclared=False a plan takes nothing away, and has a warning for each
    thing that is not declared. Else these are all there are:

    - schema X does not exist yet, so its grants were not planned (not with the
      config's create_schemas, which creates it)
    - role X holds privileges in catalog Y, so it is not dropped
    """

    # Where the cluster that the plan is for was reached: see ClusterState.
    host: str
    port: int
    # current_database(): the catalog that every change is in. None = the changes are to
    # the cluster's roles and memberships.
    catalog: str | None
    changes: tuple[Change, ...]  # in the order they have to run in
    # Undeclared roles that still own objects, for someone to decide about. In the plan
    # for a catalog only those that own something in it.
    orphaned_roles: tuple[OrphanedRole, ...]
    warnings: tuple[PlanWarning, ...]

    @classmethod
    def for_roles(
        cls,
        role_declaration: RoleDeclaration,
        state: ClusterState,
        remove_undeclared: bool = True,
    ) -> Plan:
        """Roles and memberships. A role that is not declared is locked, which takes its
        login and its memberships: it is dropped in for_cleanup. Needs no connection.

        Raises for a role that is a member of a role which is neither declared nor in
        the cluster, and for a state that was read for another environment."""
        _require_prefix(role_declaration=role_declaration, state=state)
        role_declaration = _without_ended_memberships(role_declaration=role_declaration)
        _require_parents_exist(role_declaration=role_declaration, state=state)
        return cls._of(
            state=state,
            catalog=None,
            changes=[
                *plan_role_creations(role_declaration=role_declaration, state=state),
                *plan_role_alterations(role_declaration=role_declaration, state=state),
                *plan_role_comments(role_declaration=role_declaration, state=state),
                *plan_role_settings(role_declaration=role_declaration, state=state),
                *plan_membership_additions(
                    role_declaration=role_declaration, state=state
                ),
                *plan_role_lock_outs(role_declaration=role_declaration, state=state),
                *plan_membership_removals(
                    role_declaration=role_declaration, state=state
                ),
            ],
            orphaned_roles=[
                OrphanedRole(name=name, owned_objects=state.owned_objects[name])
                for name in undeclared_roles(
                    role_declaration=role_declaration, state=state
                )
                if name in state.owned_objects
            ],
            warnings=[],
            remove_undeclared=remove_undeclared,
        )

    @classmethod
    def for_catalog(
        cls,
        role_declaration: RoleDeclaration,
        catalog: Catalog,
        state: ClusterState,
        remove_undeclared: bool = True,
    ) -> Plan:
        """The schemas and privileges in the catalog, which the state must have been read
        in. Roles that are declared and not there yet are taken to be created before: see
        for_roles. Needs no connection.

        Raises for a table creator that is neither declared nor in the cluster, and for a
        state that was read for another environment or in another catalog."""
        _require_prefix(role_declaration=role_declaration, state=state)
        if state.catalog != catalog.name:
            raise ValueError(
                f"the state was read in catalog {state.catalog!r}, not in {catalog.name!r}"
            )
        _require_creators_exist(
            role_declaration=role_declaration, catalog=catalog, state=state
        )
        create_schemas = role_declaration.config.create_schemas
        privileges = plan_privileges(
            catalog=catalog, state=state, create_schemas=create_schemas
        )
        undeclared = undeclared_roles(role_declaration=role_declaration, state=state)
        return cls._of(
            state=state,
            catalog=catalog.name,
            changes=[
                *(each for each in privileges if isinstance(each, CreateSchema)),
                *(each for each in privileges if isinstance(each, GrantPrivileges)),
                *(each for each in privileges if isinstance(each, RevokePrivileges)),
                *(
                    TakeBackPrivileges(name=name)
                    for name in undeclared
                    if name not in state.owned_objects
                    and catalog.name in state.catalogs_used.get(name, ())
                ),
            ],
            orphaned_roles=[
                OrphanedRole(name=name, owned_objects=state.owned_in_catalog[name])
                for name in undeclared
                if name in state.owned_in_catalog
            ],
            warnings=[
                PlanWarning(
                    message=f"schema {schema.name} does not exist yet, so its grants "
                    "were not planned",
                    catalog=catalog.name,
                )
                for schema in catalog.schemas
                if schema.name not in state.schemas and not create_schemas
            ],
            remove_undeclared=remove_undeclared,
        )

    @classmethod
    def for_cleanup(
        cls,
        role_declaration: RoleDeclaration,
        state: ClusterState,
        cleared_catalogs: Collection[str] = (),
        remove_undeclared: bool = True,
    ) -> Plan:
        """Drops the roles that are not declared, except those that own objects or hold
        privileges in a catalog. Needs no connection.

        cleared_catalogs is for a state that was read before the plans of those catalogs
        were applied: what the roles hold there is taken to be gone by then.

        Raises for a state that was read for another environment."""
        _require_prefix(role_declaration=role_declaration, state=state)
        changes: list[Change] = []
        warnings: list[PlanWarning] = []
        for name in undeclared_roles(role_declaration=role_declaration, state=state):
            if name in state.owned_objects:
                continue  # for_roles has it in orphaned_roles
            # DropRole takes back what it holds in the connected catalog itself.
            holds_in = sorted(
                state.catalogs_used.get(name, frozenset())
                - {state.catalog, *cleared_catalogs}
            )
            if not holds_in:
                changes.append(DropRole(name=name))
                continue
            catalogs = ", ".join(holds_in)
            warnings.append(
                PlanWarning(
                    message=f"role {name} holds privileges in catalog {catalogs}, "
                    "so it is not dropped"
                )
            )
        return cls._of(
            state=state,
            catalog=None,
            changes=changes,
            orphaned_roles=[],
            warnings=warnings,
            remove_undeclared=remove_undeclared,
        )

    def apply(self, connection: psycopg.Connection) -> None:
        """Runs the changes and commits. The connection must be to the plan's catalog,
        if it has one. See reconciling.apply.apply_changes."""
        apply_changes(changes=self.changes, connection=connection)

    @classmethod
    def _of(
        cls,
        state: ClusterState,
        catalog: str | None,
        changes: Sequence[Change],
        orphaned_roles: Sequence[OrphanedRole],
        warnings: Sequence[PlanWarning],
        remove_undeclared: bool,
    ) -> Plan:
        if not remove_undeclared:
            removals = [each for each in changes if isinstance(each, _REMOVALS)]
            changes = [each for each in changes if not isinstance(each, _REMOVALS)]
            # A role that would be locked has a warning for its drop.
            found = [_found(removal=each) for each in removals]
            warnings = [
                *warnings,
                *(
                    PlanWarning(
                        message=f"{each}, which is not declared", catalog=catalog
                    )
                    for each in found
                    if each is not None
                ),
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
        for change in changes:
            logger.debug("planned: %s", change.description)
        passwords_set = sum(
            RoleAttribute.HASHED_PASSWORD in change.changed_attributes
            for change in changes
            if isinstance(change, AlterRole)
        )
        if passwords_set:
            logger.info("%d password(s) set again, not compared", passwords_set)
        logger.info(
            "planned %d change(s) with %d warning(s) for %s",
            len(changes),
            len(warnings),
            "the cluster" if catalog is None else f"catalog {catalog}",
        )
        return cls(
            host=state.host,
            port=state.port,
            catalog=catalog,
            changes=tuple(changes),
            orphaned_roles=tuple(orphaned_roles),
            warnings=tuple(warnings),
        )


def _found(removal: Change) -> str | None:
    """What is in the cluster that the removal would take away. None for a role that
    would be locked."""
    if isinstance(removal, RemoveMembership):
        return f"{removal.member} is a member of {removal.parent}"
    if isinstance(removal, DropRole):
        return f"role {removal.name} is in the cluster"
    if isinstance(removal, TakeBackPrivileges):
        return f"{removal.name} holds privileges in the catalog"
    if isinstance(removal, RevokePrivileges):
        return (
            f"{removal.grant.grantee} has {removal.privilege_names} on {removal.target}"
        )
    return None


def _without_ended_memberships(
    role_declaration: RoleDeclaration,
) -> RoleDeclaration:
    """A membership that has ended is one that is not declared."""
    now = datetime.now(UTC)
    return replace(
        role_declaration,
        roles=tuple(
            role.without_ended_memberships(now=now) for role in role_declaration.roles
        ),
    )


def _require_prefix(role_declaration: RoleDeclaration, state: ClusterState) -> None:
    prefix = role_declaration.role_names.prefix
    if state.prefix != prefix:
        raise ValueError(
            f"the state was read for roles that start with {state.prefix!r}, "
            f"but the cluster declares roles that start with {prefix!r}"
        )


def _require_parents_exist(
    role_declaration: RoleDeclaration, state: ClusterState
) -> None:
    known = _known_roles(role_declaration=role_declaration, state=state)
    _raise_all(
        errors=[
            f"{role.name} is a member of {parent}, which is neither "
            "declared nor in the cluster"
            for role in role_declaration.roles
            for parent in role.member_of
            if parent not in known
        ]
    )


def _require_creators_exist(
    role_declaration: RoleDeclaration, catalog: Catalog, state: ClusterState
) -> None:
    known = _known_roles(role_declaration=role_declaration, state=state)
    _raise_all(
        errors=[
            f"{creator} is a table creator for schema {schema.name}, "
            "but is neither declared nor in the cluster"
            for schema in catalog.schemas
            # Only the schemas that are planned: see plan_privileges.
            if schema.name in state.schemas or role_declaration.config.create_schemas
            for creator in table_creators(declared=schema, state=state)
            if creator not in known
        ]
    )


def _known_roles(role_declaration: RoleDeclaration, state: ClusterState) -> set[str]:
    return (
        {role.name for role in role_declaration.roles}
        | set(state.roles)
        | state.other_roles
    )


def _raise_all(errors: Sequence[str]) -> None:
    """With every error at once, not only the first."""
    if not errors:
        return
    for error in errors:
        logger.error(error)
    raise ValueError("the plan cannot work: " + "; ".join(sorted(errors)))
