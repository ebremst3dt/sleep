from __future__ import annotations
import logging
from postgres.cluster import Cluster
from reconciling.change import AddMembership, RemoveMembership
from reconciling.planning.roles import undroppable_roles
from reconciling.state import ClusterState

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
    """The memberships that declared roles have and should not, and every membership
    of an undeclared role that cannot be dropped, which locks it out. Not those of
    an undeclared role that is dropped: DROP ROLE ends them."""
    declared_roles = {role.name: role for role in cluster.roles}
    undroppable = undroppable_roles(cluster=cluster, state=state)
    changes: list[RemoveMembership] = []
    for member, existing_role in sorted(state.roles.items()):
        if member in declared_roles:
            keep = declared_roles[member].member_of
        elif member in undroppable:
            keep = ()
        else:
            continue
        for parent in sorted(existing_role.member_of):
            if parent in keep:
                continue
            changes.append(RemoveMembership(member=member, parent=parent))
    return changes
