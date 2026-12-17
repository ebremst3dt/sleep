"""One cluster in Pome notation: the roles it has, and what is to become different."""

from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass
from gui.server.audit import differences
from shared.postgres.role import Role, RoleName


@dataclass(frozen=True)
class ClusterRoles:
    """The roles that are declared for one cluster."""

    cluster: str  # the store's name for the cluster
    roles: tuple[Role, ...]


@dataclass(frozen=True)
class RoleDifference:
    """What becomes different for one role."""

    role: RoleName
    is_new: bool  # it is not declared now
    lines: tuple[str, ...]  # one for each thing


@dataclass(frozen=True)
class ClusterDifference:
    """What becomes different in one cluster."""

    cluster: str  # the store's name for it
    saved: tuple[RoleDifference, ...]
    deleted: tuple[RoleName, ...]


@dataclass(frozen=True)
class ClusterChange:
    """What to do in one cluster."""

    cluster: str  # the store's name for it
    saved: tuple[Role, ...]  # the roles that become different, as they are to be
    deleted: tuple[Role, ...]  # as they are now

    def difference(self, now: Collection[Role]) -> ClusterDifference:
        """now is the roles that the cluster has."""
        before = {role.name: role for role in now}
        return ClusterDifference(
            cluster=self.cluster,
            saved=tuple(
                RoleDifference(
                    role=role.name,
                    is_new=role.name not in before,
                    lines=tuple(
                        differences(
                            before=before.get(role.name, Role(name=role.name)),
                            after=role,
                        )
                    ),
                )
                for role in self.saved
            ),
            deleted=tuple(role.name for role in self.deleted),
        )
