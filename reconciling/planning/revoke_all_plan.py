from __future__ import annotations
from dataclasses import dataclass
from postgres.cluster import ClusterRoleDeclaration
from reconciling.change import RevokeAllPrivileges
from reconciling.planning.plan import (
    OrphanedRole,
    Plan,
    removal_warnings,
    require_prefix,
    without_removals,
)
from reconciling.planning.roles import undeclared_roles
from reconciling.state import ClusterState


@dataclass(frozen=True, kw_only=True)
class RevokeAllPlan(Plan):
    """No PostgreSQL equivalent: revokes, in one catalog, every privilege of the roles
    that are not declared, so that a DropRolePlan can drop them. It must be applied on a
    connection to that catalog.

    It leaves alone a role that owns objects, in any catalog. orphaned_roles has those
    that own something in this one."""

    catalog: str  # current_database(): the catalog that every change is in
    changes: tuple[RevokeAllPrivileges, ...]

    @classmethod
    def make(
        cls,
        cluster_role_declaration: ClusterRoleDeclaration,
        cluster_state: ClusterState,
        remove_undeclared: bool = True,
    ) -> RevokeAllPlan:
        """It is for the catalog that the state was read in. That must be right before
        the plan is applied: DROP OWNED BY also drops what a role owns, so a table that
        was created after the reading would be lost. Needs no connection.

        Raises for a state that was read for another environment."""
        require_prefix(
            role_names=cluster_role_declaration.role_names, state=cluster_state
        )
        catalog = cluster_state.catalog
        undeclared = undeclared_roles(
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
        )
        changes = [
            RevokeAllPrivileges(name=name)
            for name in undeclared
            if name not in cluster_state.owned_objects
            and catalog in cluster_state.catalogs_used.get(name, ())
        ]
        plan = cls(
            host=cluster_state.host,
            port=cluster_state.port,
            catalog=catalog,
            changes=tuple(
                changes if remove_undeclared else without_removals(changes=changes)
            ),
            orphaned_roles=tuple(
                OrphanedRole(
                    name=name, owned_objects=cluster_state.owned_in_catalog[name]
                )
                for name in undeclared
                if name in cluster_state.owned_in_catalog
            ),
            warnings=()
            if remove_undeclared
            else tuple(removal_warnings(changes=changes, catalog=catalog)),
        )
        plan.log(of=f"the undeclared roles in catalog {catalog}")
        return plan
