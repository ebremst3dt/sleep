from __future__ import annotations
from dataclasses import dataclass
import logging
from logs import Colour, coloured
from postgres.cluster import Cluster
from postgres.role import RoleAttribute
from role_names import RoleNames
from reconcile.change import (
    AddMembership,
    AlterRole,
    Change,
    CommentOnRole,
    CreateRole,
    DropRole,
    GrantPrivileges,
    RemoveMembership,
    RevokePrivileges,
    SetRoleSettings,
)
from reconcile.plan.memberships import (
    plan_membership_additions,
    plan_membership_removals,
)
from reconcile.plan.privileges import plan_catalog, table_creators
from reconcile.plan.roles import (
    plan_role_alterations,
    plan_role_comments,
    plan_role_creations,
    plan_role_drops,
    plan_role_settings,
)
from reconcile.state import ClusterState

logger = logging.getLogger(__name__)


_ADDITIONS = (CreateRole, AddMembership, GrantPrivileges)
_REMOVALS = (RevokePrivileges, RemoveMembership, DropRole)


@dataclass(frozen=True)
class PlanWarning:
    """No PostgreSQL equivalent: something a plan skipped or left in place."""

    message: str  # what was skipped or left alone, and why
    # The catalog it is about. None = it is about the cluster's roles or memberships.
    catalog: str | None = None

    def __str__(self) -> str:
        return self.message


@dataclass(frozen=True)
class Plan:
    """No PostgreSQL equivalent: the changes that take the cluster from the state that
    was read to what is declared. The fields are in the order the changes have to
    run in: additions first, removals last.

    A warning says what was skipped or left in place. None of them stops the plan.
    These are all there are:

    Not compared or not planned:
    - the connection is to catalog X, so the grants in catalog Y were not planned
    - schema X does not exist yet, so its grants were not planned

    An undeclared role that is not dropped:
    - role X is not declared, but owns objects, so it is not dropped
    - role X is not declared, but holds privileges in another catalog, so it is not
      dropped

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
    grants: tuple[GrantPrivileges, ...]  # GRANT privileges
    revokes: tuple[RevokePrivileges, ...]  # REVOKE privileges
    remove_memberships: tuple[RemoveMembership, ...]  # REVOKE role FROM role
    drop_roles: tuple[DropRole, ...]  # DROP ROLE
    warnings: tuple[PlanWarning, ...]

    @classmethod
    def make(
        cls, cluster: Cluster, state: ClusterState, remove_undeclared: bool = True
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
        prefix = RoleNames(cluster.config).prefix
        if state.prefix != prefix:
            raise ValueError(
                f"the state was read for roles that start with {state.prefix!r}, "
                f"but the cluster declares roles that start with {prefix!r}"
            )
        declared_catalogs = [catalog.name for catalog in cluster.catalogs]
        declares_privileges = any(
            catalog.grants or catalog.schema_grants for catalog in cluster.catalogs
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
            "planning %d declared roles against %d roles in the cluster, "
            "remove_undeclared=%s",
            len(cluster.roles),
            len(state.roles),
            remove_undeclared,
        )
        _require_roles_exist(cluster, state)

        drop_roles = plan_role_drops(cluster, state)
        remove_memberships = plan_membership_removals(cluster, state)
        grants: list[GrantPrivileges] = []
        revokes: list[RevokePrivileges] = []
        for catalog in cluster.catalogs:
            for change in plan_catalog(catalog, state):
                if isinstance(change, GrantPrivileges):
                    grants.append(change)
                else:
                    revokes.append(change)
        warnings = _skipped(cluster, state)
        if not remove_undeclared:
            # Nothing is taken away: each removal becomes a warning that says what was
            # found.
            for removal in (*remove_memberships, *revokes, *drop_roles):
                is_revoke = isinstance(removal, RevokePrivileges)
                warnings.append(
                    PlanWarning(
                        f"{_found(removal)}, which is not declared",
                        catalog=state.catalog if is_revoke else None,
                    )
                )
            remove_memberships, revokes, drop_roles = [], [], []
        for warning in warnings:
            logger.warning(warning.message)

        plan = cls(
            host=state.host,
            port=state.port,
            catalog=state.catalog,
            create_roles=tuple(plan_role_creations(cluster, state)),
            alter_roles=tuple(plan_role_alterations(cluster, state)),
            comment_on_roles=tuple(plan_role_comments(cluster, state)),
            set_role_settings=tuple(plan_role_settings(cluster, state)),
            add_memberships=tuple(plan_membership_additions(cluster, state)),
            grants=tuple(grants),
            revokes=tuple(revokes),
            remove_memberships=tuple(remove_memberships),
            drop_roles=tuple(drop_roles),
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
                "passwords are not compared: the declared password of %d roles that "
                "already exist is set again, whether or not it changed",
                passwords_set,
            )
        logger.info(
            "planned %d changes with %d warnings", len(plan.changes), len(plan.warnings)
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
            *self.grants,
            *self.revokes,
            *self.remove_memberships,
            *self.drop_roles,
        )

    def __str__(self) -> str:
        return self.text()

    def text(self, colour: bool = False) -> str:
        """One section for the cluster, with the changes to roles and memberships,
        then one for each catalog, with the grants and revokes in it. The numbers say
        the order the changes run in: the cluster's removals run after the catalog's
        changes.

        A change starts with + when it adds something, with - when it takes
        something away, and with ~ when it changes a role that stays.

        With colour, for a terminal: what is added is green, what is taken away is
        red and a warning is yellow.
        """
        in_cluster: list[str] = []
        in_catalogs: dict[str, list[str]] = {self.catalog: []}
        for number, change in enumerate(self.changes, start=1):
            if isinstance(change, _ADDITIONS):
                line = f"  + {number}. {change.description}"
                line = coloured(line, Colour.GREEN) if colour else line
            elif isinstance(change, _REMOVALS):
                line = f"  - {number}. {change.description}"
                line = coloured(line, Colour.RED) if colour else line
            else:
                line = f"  ~ {number}. {change.description}"
            if isinstance(change, GrantPrivileges | RevokePrivileges):
                in_catalogs[self.catalog].append(line)
            else:
                in_cluster.append(line)
        for warning in self.warnings:
            line = f"  Warning: {warning.message}"
            if colour:
                line = coloured(line, Colour.YELLOW)
            if warning.catalog is None:
                in_cluster.append(line)
                continue
            if warning.catalog not in in_catalogs:
                in_catalogs[warning.catalog] = []
            in_catalogs[warning.catalog].append(line)
        if not self.changes and not self.warnings:
            in_cluster = ["  Nothing to do."]

        if self.host.startswith("/"):
            where = f"local socket in {self.host}, port {self.port}"
        else:
            where = f"{self.host}:{self.port}"
        lines = [f"Cluster {where}", *in_cluster]
        for catalog, in_catalog in in_catalogs.items():
            if in_catalog:
                lines += ["", f"Catalog {catalog}", *in_catalog]
        return "\n".join(lines)


def _found(removal: RemoveMembership | RevokePrivileges | DropRole) -> str:
    """What is in the cluster that the removal would take away."""
    if isinstance(removal, RemoveMembership):
        return f"{removal.member} is a member of {removal.parent}"
    if isinstance(removal, DropRole):
        return f"role {removal.name} is in the cluster"
    return f"{removal.grant.grantee} has {removal.privilege_names} on {removal.target}"


def _skipped(cluster: Cluster, state: ClusterState) -> list[PlanWarning]:
    """A warning for each thing the planning functions leave out: an undeclared role
    that cannot be dropped, the grants of a catalog other than the connected one,
    and the grants of a schema that does not exist yet."""
    declared = {role.name for role in cluster.roles}
    warnings: list[PlanWarning] = []
    for name in sorted(state.roles):
        if name in declared:
            continue
        if name in state.roles_owning_objects:
            warnings.append(
                PlanWarning(
                    f"role {name} is not declared, but owns objects, so it is not "
                    "dropped"
                )
            )
        elif name in state.roles_used_in_other_catalogs:
            warnings.append(
                PlanWarning(
                    f"role {name} is not declared, but holds privileges in another "
                    "catalog, so it is not dropped"
                )
            )
    for catalog in cluster.catalogs:
        if catalog.name != state.catalog:
            if catalog.grants or catalog.schema_grants:
                warnings.append(
                    PlanWarning(
                        f"the connection is to catalog {state.catalog}, so the "
                        f"grants in catalog {catalog.name} were not planned",
                        catalog=catalog.name,
                    )
                )
            continue
        for grants in catalog.schema_grants:
            if grants.schema not in state.schemas:
                warnings.append(
                    PlanWarning(
                        f"schema {grants.schema} does not exist yet, so its grants "
                        "were not planned",
                        catalog=catalog.name,
                    )
                )
    return warnings


def _require_roles_exist(cluster: Cluster, state: ClusterState) -> None:
    """Raises with every missing role at once, not only the first."""
    known = {role.name for role in cluster.roles} | set(state.roles) | state.other_roles
    errors: list[str] = []
    for role in cluster.roles:
        for parent in role.member_of:
            if parent not in known:
                errors.append(
                    f"{role.name} is a member of {parent}, which is neither "
                    "declared nor in the cluster"
                )
    for catalog in cluster.catalogs:
        # Only the schemas that are planned: see plan_catalog.
        if catalog.name != state.catalog:
            continue
        for grants in catalog.schema_grants:
            if grants.schema not in state.schemas:
                continue
            for creator in table_creators(grants, state):
                if creator not in known:
                    errors.append(
                        f"{creator} is a table creator for schema {grants.schema}, "
                        "but is neither declared nor in the cluster"
                    )
    if errors:
        for error in errors:
            logger.error(error)
        raise ValueError("the plan cannot work: " + "; ".join(sorted(errors)))
