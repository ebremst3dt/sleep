from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass
from postgres.cluster import ClusterRoleDeclaration
from reconciling.change import DropRole
from reconciling.planning.plan import (
    Plan,
    PlanWarning,
    removal_warnings,
    require_prefix,
    without_removals,
)
from reconciling.planning.roles import undeclared_roles
from reconciling.state import ClusterState


@dataclass(frozen=True, kw_only=True)
class DropRolePlan(Plan):
    """No PostgreSQL equivalent: drops the roles that are not declared, after a
    TakeBackPlan for each catalog they had privileges in.

    It leaves alone a role that owns objects, which ClusterRolePlan has in its orphaned_roles,
    and one that still holds privileges in a catalog, which it warns about."""

    changes: tuple[DropRole, ...]

    @classmethod
    def make(
        cls,
        cluster_role_declaration: ClusterRoleDeclaration,
        cluster_state: ClusterState,
        cleared_catalogs: Collection[str] = (),
        remove_undeclared: bool = True,
    ) -> DropRolePlan:
        """Needs no connection.

        cleared_catalogs is for a state that was read before the plans of those catalogs
        were applied: what the roles hold there is taken to be gone by then.

        Raises for a state that was read for another environment."""
        require_prefix(
            role_names=cluster_role_declaration.role_names, state=cluster_state
        )
        changes: list[DropRole] = []
        warnings: list[PlanWarning] = []
        for name in undeclared_roles(
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
        ):
            if name in cluster_state.owned_objects:
                continue
            # DropRole takes back what it holds in the connected catalog itself.
            holds_in = sorted(
                cluster_state.catalogs_used.get(name, frozenset())
                - {cluster_state.catalog, *cleared_catalogs}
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
        if not remove_undeclared:
            warnings += removal_warnings(changes=changes, catalog=None)
            changes = without_removals(changes=changes)
        plan = cls(
            host=cluster_state.host,
            port=cluster_state.port,
            catalog=None,
            changes=tuple(changes),
            orphaned_roles=(),
            warnings=tuple(warnings),
        )
        plan.log(of="the roles to drop")
        return plan
