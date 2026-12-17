from __future__ import annotations
import logging
from api.cluster import ClusterRoleDeclaration
from api.reconciling.planning.roles import undeclared_roles
from api.reconciling.reading.state import ClusterState
from api.reconciling.writing.change import AddMembership, RemoveMembership

logger = logging.getLogger(__name__)


def plan_membership_additions(
    cluster_role_declaration: ClusterRoleDeclaration,
    cluster_state: ClusterState,
) -> list[AddMembership]:
    """Only for roles that exist: creating a role sets its memberships."""
    changes: list[AddMembership] = []
    for role in cluster_role_declaration.roles_in_creation_order():
        existing_role = cluster_state.roles.get(role.name)
        if existing_role is None:
            continue
        for parent in role.member_of:
            if parent in existing_role.member_of:
                logger.debug("%s is already a member of %s", role.name, parent)
                continue
            changes.append(AddMembership(member=role.name, parent=parent))
    return changes


def plan_membership_removals(
    cluster_role_declaration: ClusterRoleDeclaration,
    cluster_state: ClusterState,
) -> list[RemoveMembership]:
    """The memberships that declared roles have and should not, and every membership
    of an undeclared role."""
    declared_roles = {role.name: role for role in cluster_role_declaration.roles}
    undeclared = undeclared_roles(
        cluster_role_declaration=cluster_role_declaration,
        cluster_state=cluster_state,
    )
    changes: list[RemoveMembership] = []
    for member, existing_role in sorted(cluster_state.roles.items()):
        keep = () if member in undeclared else declared_roles[member].member_of
        for parent in sorted(existing_role.member_of):
            if parent in keep:
                continue
            changes.append(RemoveMembership(member=member, parent=parent))
    return changes
