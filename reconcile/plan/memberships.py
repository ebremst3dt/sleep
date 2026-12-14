from __future__ import annotations
import logging
from postgres.cluster import Cluster
from reconcile.change import AddMembership, RemoveMembership
from reconcile.state import ClusterState

logger = logging.getLogger(__name__)


def plan_membership_additions(
    cluster: Cluster, state: ClusterState
) -> list[AddMembership]:
    """Only for roles that exist: creating a role sets its memberships."""
    changes: list[AddMembership] = []
    for role in cluster.roles_in_creation_order():
        existing_role = state.roles.get(role.name)
        if existing_role is None:
            continue
        for parent in role.member_of:
            if parent in existing_role.member_of:
                logger.debug("%s is already a member of %s", role.name, parent)
                continue
            changes.append(AddMembership(member=role.name, parent=parent))
    return changes


def plan_membership_removals(
    cluster: Cluster, state: ClusterState
) -> list[RemoveMembership]:
    """Only the memberships that declared roles have and should not."""
    declared_roles = {role.name: role for role in cluster.roles}
    changes: list[RemoveMembership] = []
    for member, existing_role in sorted(state.roles.items()):
        if member not in declared_roles:
            continue
        for parent in sorted(existing_role.member_of):
            if parent in declared_roles[member].member_of:
                continue
            changes.append(RemoveMembership(member, parent))
    return changes
