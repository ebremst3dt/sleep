from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from api.reconciling.planning.plan import PlanSummary


@dataclass(frozen=True, kw_only=True)
class Result:
    """No PostgreSQL equivalent: what the results of the steps below have in common. It is
    never used by itself."""

    started_at: datetime
    finished_at: datetime
    # False = nothing was changed. Only a DropRoleResult, which has a transaction for
    # each catalog, can have changed something then.
    success: bool
    error: str | None  # why it failed. None = it did not.
    plan: PlanSummary | None  # None = it failed before there was a plan


@dataclass(frozen=True, kw_only=True)
class ReconcileClusterRoleResult(Result):
    """No PostgreSQL equivalent: how the step for the cluster's roles and memberships
    went."""


@dataclass(frozen=True, kw_only=True)
class ReconcileCatalogResult(Result):
    """No PostgreSQL equivalent: how the step for one catalog went."""

    catalog: str  # datname: the catalog that was connected to


@dataclass(frozen=True, kw_only=True)
class RevokeAllPrivilegesResult(Result):
    """No PostgreSQL equivalent: how it went to revoke, in one catalog, the privileges
    of the roles that are not declared. Not stored by itself: it becomes a part of the
    DropRoleResult."""

    catalog: str  # datname: the catalog that was connected to


@dataclass(frozen=True, kw_only=True)
class DropRoleResult(Result):
    """No PostgreSQL equivalent: how the cleanup went, which drops the roles that are
    not declared."""


@dataclass(frozen=True)
class PreviewClusterResult:
    """No PostgreSQL equivalent: what reconciling a cluster would do now. A success is
    then only that the plan could be made."""

    roles: ReconcileClusterRoleResult  # the cluster's roles and memberships
    # One for each declared catalog. Empty when the step for the roles failed: the
    # privileges need the roles.
    catalogs: tuple[ReconcileCatalogResult, ...]
    cleanup: DropRoleResult | None  # roles that are dropped. None = the roles failed.


@dataclass(frozen=True)
class ReconcileClusterResult:
    """No PostgreSQL equivalent: how it went one time the app reconciled a cluster:
    first its roles, then each catalog that is declared for it, and last the roles to
    drop."""

    id: int
    cluster: str  # the app's own name for the cluster
    started_at: datetime
    finished_at: datetime
    # The same as in PreviewClusterResult.
    roles: ReconcileClusterRoleResult
    catalogs: tuple[ReconcileCatalogResult, ...]
    cleanup: DropRoleResult | None


@dataclass(frozen=True)
class ReconcilePlatformResult:
    """No PostgreSQL equivalent: how one check of the timers went. Not stored itself."""

    # One for each cluster that was due, in the order they were reconciled.
    clusters: tuple[ReconcileClusterResult, ...]
