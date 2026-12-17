"""The platform as Pome notation can say it, as it is declared now."""

from __future__ import annotations
from dataclasses import dataclass
from gui.server.granters import Granter
from gui.server.people import Person
from gui.server.pome_notation.cluster import ClusterRoles
from shared.platform import PlatformName
from shared.postgres.role import Role


@dataclass(frozen=True)
class PomePlatform:
    """Everything that Pome notation can say about the platform. Not the carts, the
    requests and the audit log."""

    name: PlatformName
    clusters: tuple[ClusterRoles, ...]
    people: tuple[Person, ...]
    granters: tuple[Granter, ...] = ()

    def roles_in(self, cluster: str) -> tuple[Role, ...] | None:
        """None when there is no such cluster."""
        for each in self.clusters:
            if each.cluster == cluster:
                return each.roles
        return None
