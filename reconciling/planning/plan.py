"""What all plans have in common: see cluster_role_plan, catalog_plan, take_back_plan
and drop_role_plan."""

from __future__ import annotations
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
import logging
import psycopg
from postgres.role import RoleAttribute, RoleName
from reconciling.apply import apply_changes
from reconciling.change import (
    AddMembership,
    AlterRole,
    Change,
    CreateRole,
    CreateSchema,
    DropRole,
    GrantPrivileges,
    LockOutRole,
    RemoveMembership,
    RevokePrivileges,
    TakeBackPrivileges,
)
from reconciling.state import CatalogState, ClusterState
from role_names import RoleNames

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
class PlannedChange:
    """No PostgreSQL equivalent: one change of a plan, as it is stored and as the API
    returns it. Without
    its statements, which can hold a password hash."""

    kind: ChangeKind  # whether it adds, removes or alters
    description: str  # such as "create role slp_local_dev_human_bob"
    # current_database(): the catalog the change is in. None = it is to the
    # cluster's roles or memberships.
    catalog: str | None


@dataclass(frozen=True)
class PlanSummary:
    """No PostgreSQL equivalent: a Plan as it is stored with a step and as the API
    returns it. The changes are in the order they run in."""

    # Where the cluster that the plan is for was reached.
    host: str
    port: int
    # current_database(): the catalog the plan is for. None = it is for the cluster's
    # roles and memberships, or for several catalogs: each change has its own.
    catalog: str | None
    changes: tuple[PlannedChange, ...]
    # Undeclared roles that still own objects, for someone to decide about.
    orphaned_roles: tuple[OrphanedRole, ...]
    warnings: tuple[PlanWarning, ...]


def joined_summary(summaries: Sequence[PlanSummary]) -> PlanSummary | None:
    """One summary for a step that has several plans, in the order they run in. A role
    that is orphaned in several has all that it owns. None when there are none."""
    if not summaries:
        return None
    owned_objects: dict[RoleName, tuple[str, ...]] = {}
    for summary in summaries:
        for orphaned in summary.orphaned_roles:
            owned_before = owned_objects.get(orphaned.name, ())
            owned_objects[orphaned.name] = owned_before + orphaned.owned_objects
    return PlanSummary(
        host=summaries[0].host,
        port=summaries[0].port,
        catalog=None,
        changes=tuple(change for summary in summaries for change in summary.changes),
        orphaned_roles=tuple(
            OrphanedRole(name=name, owned_objects=owned)
            for name, owned in owned_objects.items()
        ),
        warnings=tuple(
            warning for summary in summaries for warning in summary.warnings
        ),
    )


@dataclass(frozen=True, kw_only=True)
class Plan:
    """No PostgreSQL equivalent: the changes of one step towards what is declared. Each
    kind has its own class, with a make: ClusterRolePlan, then CatalogPlan for each
    declared catalog, and for the roles that are not declared TakeBackPlan for each
    catalog they have something in, then DropRolePlan.

    A warning says what was skipped or left in place. None of them stops the plan. With
    remove_undeclared=False, make plans nothing that takes something away, and has a
    warning for each thing that is not declared.
    """

    # Where the cluster that the plan is for was reached: see ClusterState.
    host: str
    port: int
    # current_database(): the catalog that every change is in. None = they are to the
    # cluster's roles and memberships.
    catalog: str | None
    changes: tuple[Change, ...]  # in the order they have to run in
    # Undeclared roles that still own objects, for someone to decide about.
    orphaned_roles: tuple[OrphanedRole, ...]
    warnings: tuple[PlanWarning, ...]

    def apply(self, connection: psycopg.Connection) -> None:
        """Runs the changes and commits. See reconciling.apply.apply_changes."""
        apply_changes(changes=self.changes, connection=connection)

    def summary(self) -> PlanSummary:
        return PlanSummary(
            host=self.host,
            port=self.port,
            catalog=self.catalog,
            changes=tuple(
                PlannedChange(
                    kind=change_kind(change=change),
                    description=change.description,
                    catalog=self.catalog,
                )
                for change in self.changes
            ),
            orphaned_roles=self.orphaned_roles,
            warnings=self.warnings,
        )

    def log(self, of: str) -> None:
        """of is what the plan is for, such as "the roles"."""
        for orphaned in self.orphaned_roles:
            logger.warning(
                "orphaned role %s owns %d object(s)",
                orphaned.name,
                len(orphaned.owned_objects),
                extra={"orphaned": True},
            )
        for warning in self.warnings:
            logger.warning(warning.message)
        for change in self.changes:
            logger.debug("planned: %s", change.description)
        passwords_set = sum(
            RoleAttribute.HASHED_PASSWORD in change.changed_attributes
            for change in self.changes
            if isinstance(change, AlterRole)
        )
        if passwords_set:
            logger.info("%d password(s) set again, not compared", passwords_set)
        logger.info(
            "planned %d change(s) with %d warning(s) for %s",
            len(self.changes),
            len(self.warnings),
            of,
        )


def without_removals[C: Change](changes: Sequence[C]) -> list[C]:
    return [change for change in changes if not isinstance(change, _REMOVALS)]


def removal_warnings(
    changes: Sequence[Change], catalog: str | None
) -> list[PlanWarning]:
    """One for each thing that the changes would take away. A role that would be locked
    has none: it has one for its drop."""
    found = [_found(removal=each) for each in changes if isinstance(each, _REMOVALS)]
    return [
        PlanWarning(message=f"{each}, which is not declared", catalog=catalog)
        for each in found
        if each is not None
    ]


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


def require_prefix(role_names: RoleNames, state: ClusterState | CatalogState) -> None:
    prefix = role_names.prefix
    if state.prefix != prefix:
        raise ValueError(
            f"the state was read for roles that start with {state.prefix!r}, "
            f"but the cluster declares roles that start with {prefix!r}"
        )
