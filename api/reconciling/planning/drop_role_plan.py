from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass
from api.cluster import ClusterRoleDeclaration
from api.reconciling.planning.plan import (
    Plan,
    PlanWarning,
    removal_warnings,
    require_prefix,
    without_removals,
)
from api.reconciling.planning.roles import undeclared_roles
from api.reconciling.reading.state import ClusterState
from api.reconciling.writing.change import DropRole


@dataclass(frozen=True, kw_only=True)
class DropRolePlan(Plan):
    """No PostgreSQL equivalent: drops the roles that are not declared, after a
    RevokeAllPlan for each catalog they had privileges in.

    It leaves alone a role that owns objects, which ClusterRolePlan has in its orphaned_roles,
    and one that still holds privileges in a catalog, which it warns about."""

    changes: tuple[DropRole, ...]

    @classmethod
    def make(
        cls,
        connected_catalog: str,
        cluster_role_declaration: ClusterRoleDeclaration,
        cluster_state: ClusterState,
        cleared_catalogs: Collection[str] = (),
        remove_undeclared: bool = True,
    ) -> DropRolePlan:
        """connected_catalog is the one that the plan is applied in. Needs no connection.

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
            # DropRole revokes what it holds in the connected catalog itself.
            holds_in = sorted(
                cluster_state.catalogs_used.get(name, frozenset())
                - {connected_catalog, *cleared_catalogs}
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
            catalog=None,
            changes=tuple(changes),
            orphaned_roles=(),
            warnings=tuple(warnings),
        )
        plan.log(of="the roles to drop")
        return plan
