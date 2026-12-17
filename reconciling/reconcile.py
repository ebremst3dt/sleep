from __future__ import annotations
from collections.abc import Collection
from datetime import UTC, datetime
import logging
import psycopg
from postgres.catalog import Catalog
from postgres.cluster import Cluster, RoleDeclaration
from reconciling.apply import failure_message
from reconciling.planning.plan import Plan
from reconciling.planning.summary import PlanSummary
from reconciling.reading.read import read_cluster_state
from store.results import (
    DropRoleResult,
    ReconcileCatalogResult,
    ReconcileRoleResult,
    ReconcileClusterResult,
    ReconcilePlatformResult,
    Steps,
)
from store.store import Store

logger = logging.getLogger(__name__)

# The catalog to connect to for what is not in any catalog: roles and memberships.
_CATALOG_FOR_THE_CLUSTER = "postgres"


def reconcile_platform(
    store: Store, clusters: Collection[Cluster]
) -> ReconcilePlatformResult:
    """Reconciles each of these clusters whose timer says it is time: see
    store.store.Store.cluster_due_for_reconcile. One that is not in the store is added
    to it first. One that is in the store and not given is left alone. Commits what it
    stores."""
    store.track_clusters(clusters=clusters)
    store.commit()
    reconcile_cluster_results: list[ReconcileClusterResult] = []
    for cluster in clusters:
        if store.cluster_due_for_reconcile(cluster=cluster):
            reconcile_cluster_results.append(
                reconcile_cluster(store=store, cluster=cluster)
            )
    return ReconcilePlatformResult(clusters=tuple(reconcile_cluster_results))


def reconcile_cluster(store: Store, cluster: Cluster) -> ReconcileClusterResult:
    """The cluster's roles, then each catalog that is declared for it,
    and last the roles to drop. Each plan is applied.

    All of it works towards the declaration as it was at the start. When the roles fail,
    the rest is skipped, because it needs them. When a catalog fails, the others go on.
    Commits the result.
    """
    started_at = datetime.now(UTC)
    logger.info("reconciling cluster %s", cluster.name)
    cluster_declaration = store.get_cluster_declaration(cluster=cluster)
    role_declaration = cluster_declaration.role_declaration
    reconcile_catalog_results: list[ReconcileCatalogResult] = []
    drop_role_result: DropRoleResult | None = None

    reconcile_role_result = reconcile_roles(
        cluster=cluster, role_declaration=role_declaration
    )

    if reconcile_role_result.success:
        for catalog in cluster_declaration.catalogs:
            reconcile_catalog_results.append(
                reconcile_catalog(
                    cluster=cluster,
                    role_declaration=role_declaration,
                    catalog=catalog,
                )
            )
        drop_role_result = drop_undeclared_roles(
            cluster=cluster, role_declaration=role_declaration
        )

    finished_at = datetime.now(UTC)
    result = store.save_reconcile_cluster_result(
        cluster=cluster.name,
        started_at=started_at,
        finished_at=finished_at,
        reconcile_role_result=reconcile_role_result,
        reconcile_catalog_results=reconcile_catalog_results,
        drop_role_result=drop_role_result,
    )

    store.commit()
    logger.info("reconciled cluster %s, result %d", cluster.name, result.id)
    return result


def record_unreachable_cluster(
    store: Store, cluster: str, error: Exception
) -> ReconcileClusterResult:
    """A result whose first step failed with this error, for a cluster that there is
    no way to connect to. Commits it."""
    logger.error("cluster %s cannot be reconciled: %s", cluster, error)
    now = datetime.now(UTC)
    result = store.save_reconcile_cluster_result(
        cluster=cluster,
        started_at=now,
        finished_at=now,
        reconcile_role_result=ReconcileRoleResult(
            started_at=now,
            finished_at=now,
            success=False,
            error=failure_message(error=error),
            plan=None,
        ),
    )
    store.commit()
    return result


def reconcile_roles(
    cluster: Cluster, role_declaration: RoleDeclaration
) -> ReconcileRoleResult:
    """The cluster level: roles and memberships. A role that is no longer declared is
    locked here, and dropped by drop_undeclared_roles."""
    started_at = datetime.now(UTC)
    plan: Plan | None = None
    error: str | None = None
    
    try:
        with cluster.connect(catalog=_CATALOG_FOR_THE_CLUSTER) as connection:
            state = read_cluster_state(
                names=role_declaration.role_names, connection=connection
            )
            plan = Plan.for_roles(role_declaration=role_declaration, state=state)
            plan.apply(connection=connection)
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("reconciling the roles of %s failed", cluster.name)
        error = failure_message(error=exception)

    return ReconcileRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=None if plan is None else PlanSummary.of(plan=plan),
    )


def reconcile_catalog(
    cluster: Cluster, role_declaration: RoleDeclaration, catalog: Catalog
) -> ReconcileCatalogResult:
    """The catalog level: the schemas and privileges in one catalog. The roles must be
    there already."""
    started_at = datetime.now(UTC)
    plan: Plan | None = None
    error: str | None = None
    try:
        with cluster.connect(catalog=catalog.name) as connection:
            state = read_cluster_state(
                names=role_declaration.role_names, connection=connection
            )
            plan = Plan.for_catalog(
                role_declaration=role_declaration, catalog=catalog, state=state
            )
            plan.apply(connection=connection)
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception(
            "reconciling catalog %s of %s failed", catalog.name, cluster.name
        )
        error = failure_message(error=exception)
    return ReconcileCatalogResult(
        catalog=catalog.name,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=None if plan is None else PlanSummary.of(plan=plan),
    )


def drop_undeclared_roles(
    cluster: Cluster, role_declaration: RoleDeclaration
) -> DropRoleResult:
    """The cluster level again: a role can only be dropped after every catalog has
    taken back its privileges."""
    started_at = datetime.now(UTC)
    plan: Plan | None = None
    error: str | None = None
    try:
        with cluster.connect(catalog=_CATALOG_FOR_THE_CLUSTER) as connection:
            state = read_cluster_state(
                names=role_declaration.role_names, connection=connection
            )
            plan = Plan.for_cleanup(role_declaration=role_declaration, state=state)
            plan.apply(connection=connection)
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("dropping roles of %s failed", cluster.name)
        error = failure_message(error=exception)
    return DropRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=None if plan is None else PlanSummary.of(plan=plan),
    )


def preview_cluster(store: Store, cluster: Cluster) -> Steps:
    """What reconcile_cluster would do now. Only reads the cluster, and records nothing."""
    cluster_declaration = store.get_cluster_declaration(cluster=cluster)
    role_declaration = cluster_declaration.role_declaration
    reconcile_role_result = _preview_roles(
        cluster=cluster, role_declaration=role_declaration
    )
    if not reconcile_role_result.success:
        return Steps(roles=reconcile_role_result, catalogs=(), cleanup=None)
    reconcile_catalog_results = tuple(
        _preview_catalog(
            cluster=cluster, role_declaration=role_declaration, catalog=catalog
        )
        for catalog in cluster_declaration.catalogs
    )
    drop_role_result = _preview_drops(
        cluster=cluster,
        role_declaration=role_declaration,
        catalogs=cluster_declaration.catalogs,
    )
    return Steps(
        roles=reconcile_role_result,
        catalogs=reconcile_catalog_results,
        cleanup=drop_role_result,
    )


def _preview_roles(
    cluster: Cluster, role_declaration: RoleDeclaration
) -> ReconcileRoleResult:
    started_at = datetime.now(UTC)
    plan: Plan | None = None
    error: str | None = None
    try:
        with cluster.connect(catalog=_CATALOG_FOR_THE_CLUSTER) as connection:
            state = read_cluster_state(
                names=role_declaration.role_names, connection=connection
            )
            plan = Plan.for_roles(role_declaration=role_declaration, state=state)
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("planning the roles of %s failed", cluster.name)
        error = failure_message(error=exception)
    return ReconcileRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=None if plan is None else PlanSummary.of(plan=plan),
    )


def _preview_catalog(
    cluster: Cluster, role_declaration: RoleDeclaration, catalog: Catalog
) -> ReconcileCatalogResult:
    started_at = datetime.now(UTC)
    plan: Plan | None = None
    error: str | None = None
    try:
        with cluster.connect(catalog=catalog.name) as connection:
            state = read_cluster_state(
                names=role_declaration.role_names, connection=connection
            )
            plan = Plan.for_catalog(
                role_declaration=role_declaration, catalog=catalog, state=state
            )
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("planning catalog %s of %s failed", catalog.name, cluster.name)
        error = failure_message(error=exception)
    return ReconcileCatalogResult(
        catalog=catalog.name,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=None if plan is None else PlanSummary.of(plan=plan),
    )


def _preview_drops(
    cluster: Cluster, role_declaration: RoleDeclaration, catalogs: Collection[Catalog]
) -> DropRoleResult:
    started_at = datetime.now(UTC)
    plan: Plan | None = None
    error: str | None = None
    try:
        with cluster.connect(catalog=_CATALOG_FOR_THE_CLUSTER) as connection:
            state = read_cluster_state(
                names=role_declaration.role_names, connection=connection
            )
            plan = Plan.for_cleanup(
                role_declaration=role_declaration,
                state=state,
                # They have taken back nothing yet.
                cleared_catalogs=[catalog.name for catalog in catalogs],
            )
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("planning the dropped roles of %s failed", cluster.name)
        error = failure_message(error=exception)
    return DropRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=None if plan is None else PlanSummary.of(plan=plan),
    )
