from __future__ import annotations
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import logging
from postgres.cluster import ClusterRoleDeclaration
from reconciling.change import ClusterRoleChange
from reconciling.planning.memberships import (
    plan_membership_additions,
    plan_membership_removals,
)
from reconciling.planning.plan import (
    OrphanedRole,
    Plan,
    removal_warnings,
    require_prefix,
    without_removals,
)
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


@dataclass(frozen=True, kw_only=True)
class ClusterRolePlan(Plan):
    """No PostgreSQL equivalent: the changes to the cluster's roles and memberships. A
    role that is not declared is locked, which takes its login and its memberships. It is
    dropped by a DropRolePlan."""

    changes: tuple[ClusterRoleChange, ...]

    @classmethod
    def make(
        cls,
        cluster_role_declaration: ClusterRoleDeclaration,
        cluster_state: ClusterState,
        remove_undeclared: bool = True,
    ) -> ClusterRolePlan:
        """Needs no connection.

        Raises for a role that is a member of a role which is neither declared nor in
        the cluster, and for a state that was read for another environment."""
        require_prefix(
            role_names=cluster_role_declaration.role_names, state=cluster_state
        )
        cluster_role_declaration = _without_ended_memberships(
            cluster_role_declaration=cluster_role_declaration
        )
        _require_parents_exist(
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
        )
        changes: list[ClusterRoleChange] = [
            *plan_role_creations(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            ),
            *plan_role_alterations(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            ),
            *plan_role_comments(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            ),
            *plan_role_settings(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            ),
            *plan_membership_additions(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            ),
            *plan_role_lock_outs(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            ),
            *plan_membership_removals(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            ),
        ]
        plan = cls(
            host=cluster_state.host,
            port=cluster_state.port,
            catalog=None,
            changes=tuple(
                changes if remove_undeclared else without_removals(changes=changes)
            ),
            orphaned_roles=tuple(
                OrphanedRole(name=name, owned_objects=cluster_state.owned_objects[name])
                for name in undeclared_roles(
                    cluster_role_declaration=cluster_role_declaration,
                    cluster_state=cluster_state,
                )
                if name in cluster_state.owned_objects
            ),
            warnings=()
            if remove_undeclared
            else tuple(removal_warnings(changes=changes, catalog=None)),
        )
        plan.log(of="the roles")
        return plan


def _without_ended_memberships(
    cluster_role_declaration: ClusterRoleDeclaration,
) -> ClusterRoleDeclaration:
    """A membership that has ended is one that is not declared."""
    now = datetime.now(UTC)
    return replace(
        cluster_role_declaration,
        roles=tuple(
            role.without_ended_memberships(now=now)
            for role in cluster_role_declaration.roles
        ),
    )


def _require_parents_exist(
    cluster_role_declaration: ClusterRoleDeclaration,
    cluster_state: ClusterState,
) -> None:
    known = (
        {role.name for role in cluster_role_declaration.roles}
        | set(cluster_state.roles)
        | cluster_state.other_roles
    )
    errors = sorted(
        f"{role.name} is a member of {parent}, which is neither "
        "declared nor in the cluster"
        for role in cluster_role_declaration.roles
        for parent in role.member_of
        if parent not in known
    )
    if not errors:
        return
    # Every one of them, not only the first.
    for error in errors:
        logger.error(error)
    raise ValueError("the plan cannot work: " + "; ".join(errors))
