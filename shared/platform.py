from __future__ import annotations
from dataclasses import dataclass
from typing import NewType


@dataclass(frozen=True)
class ClusterSettings:
    """No PostgreSQL equivalent: where a cluster is reached, and how the app treats it.
    What should be in it is a ClusterDeclaration."""

    name: str  # the app's own name for the cluster
    host: str  # the host, or the directory of its socket
    port: int  # the port it listens on
    # No PostgreSQL equivalent: how many minutes pass between two reconciles of the
    # cluster. None = the timer is off for it.
    reconcile_minutes: int | None


# No PostgreSQL equivalent: what the platform is called, such as "rolekeeper". Any text
# that is not empty, from RK_PLATFORM_NAME. Not the short name that the role names start
# with: that is platform_short_name in shared.role_names.RoleNameConfig.
PlatformName = NewType("PlatformName", str)


@dataclass(frozen=True)
class Platform:
    """No PostgreSQL equivalent: the clusters that one running app manages."""

    name: PlatformName  # the config's platform_name
    clusters: list[ClusterSettings]  # the clusters in the store that are part of it
