from __future__ import annotations
import logging
from postgres.cluster import RoleDeclaration
from reconciling.change import AddMembership, RemoveMembership
from reconciling.planning.roles import undeclared_roles
from reconciling.state import ClusterState

logger = logging.getLogger(__name__)


def plan_membership_additions(
    role_declaration: RoleDeclaration, state: ClusterState
) -> list[AddMembership]:
    """Only for roles that exist: creating a role sets its memberships."""
    changes: list[AddMembership] = []
    for role in role_declaration.roles_in_creation_order():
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
    role_declaration: RoleDeclaration, state: ClusterState
) -> list[RemoveMembership]:
    """The memberships that declared roles have and should not, and every membership
    of an undeclared role."""
    declared_roles = {role.name: role for role in role_declaration.roles}
    undeclared = undeclared_roles(role_declaration=role_declaration, state=state)
    changes: list[RemoveMembership] = []
    for member, existing_role in sorted(state.roles.items()):
        keep = () if member in undeclared else declared_roles[member].member_of
        for parent in sorted(existing_role.member_of):
            if parent in keep:
                continue
            changes.append(RemoveMembership(member=member, parent=parent))
    return changes
