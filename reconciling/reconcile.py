from __future__ import annotations
from collections.abc import Collection
from datetime import UTC, datetime
import logging
import psycopg
from postgres.catalog import Catalog
from postgres.cluster import Cluster, ClusterRoleDeclaration
from reconciling.apply import failure_message
from reconciling.planning.catalog_plan import CatalogPlan
from reconciling.planning.drop_role_plan import DropRolePlan
from reconciling.planning.cluster_role_plan import ClusterRolePlan
from reconciling.planning.plan import PlanSummary
from reconciling.reading.read import read_catalog_state, read_cluster_state
from store.results import (
    DropRoleResult,
    ReconcileCatalogResult,
    ReconcileClusterRoleResult,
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
    cluster_role_declaration = cluster_declaration.cluster_role_declaration
    reconcile_catalog_results: list[ReconcileCatalogResult] = []
    drop_role_result: DropRoleResult | None = None

    reconcile_cluster_role_result = reconcile_cluster_roles(
        cluster=cluster, cluster_role_declaration=cluster_role_declaration
    )

    if reconcile_cluster_role_result.success:
        for catalog in cluster_declaration.catalogs:
            reconcile_catalog_results.append(
                reconcile_catalog(
                    cluster=cluster,
                    cluster_role_declaration=cluster_role_declaration,
                    catalog=catalog,
                )
            )
        drop_role_result = drop_undeclared_roles(
            cluster=cluster, cluster_role_declaration=cluster_role_declaration
        )

    finished_at = datetime.now(UTC)
    result = store.save_reconcile_cluster_result(
        cluster=cluster.name,
        started_at=started_at,
        finished_at=finished_at,
        reconcile_cluster_role_result=reconcile_cluster_role_result,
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
        reconcile_cluster_role_result=ReconcileClusterRoleResult(
            started_at=now,
            finished_at=now,
            success=False,
            error=failure_message(error=error),
            plan=None,
        ),
    )
    store.commit()
    return result


def reconcile_cluster_roles(
    cluster: Cluster, cluster_role_declaration: ClusterRoleDeclaration
) -> ReconcileClusterRoleResult:
    """The cluster level: roles and memberships. A role that is no longer declared is
    locked here, and dropped by drop_undeclared_roles."""
    started_at = datetime.now(UTC)
    plan_summary: PlanSummary | None = None
    error: str | None = None

    try:
        with cluster.connect(catalog=_CATALOG_FOR_THE_CLUSTER) as connection:
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names, connection=connection
            )
            cluster_role_plan = ClusterRolePlan.make(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            )
            plan_summary = cluster_role_plan.summary()
            cluster_role_plan.apply(connection=connection)
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("failed to reconcile the roles of %s", cluster.name)
        error = failure_message(error=exception)

    return ReconcileClusterRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=plan_summary,
    )


def reconcile_catalog(
    cluster: Cluster, cluster_role_declaration: ClusterRoleDeclaration, catalog: Catalog
) -> ReconcileCatalogResult:
    """The catalog level: the schemas and privileges in one catalog. The roles must be
    there already."""
    started_at = datetime.now(UTC)
    plan_summary: PlanSummary | None = None
    error: str | None = None
    try:
        with cluster.connect(catalog=catalog.name) as connection:
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names, connection=connection
            )
            catalog_state = read_catalog_state(
                names=cluster_role_declaration.role_names, connection=connection
            )
            catalog_plan = CatalogPlan.make(
                cluster_role_declaration=cluster_role_declaration,
                catalog=catalog,
                cluster_state=cluster_state,
                catalog_state=catalog_state,
            )
            plan_summary = catalog_plan.summary()
            catalog_plan.apply(connection=connection)
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception(
            "failed to reconcile catalog %s of %s", catalog.name, cluster.name
        )
        error = failure_message(error=exception)
    return ReconcileCatalogResult(
        catalog=catalog.name,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=plan_summary,
    )


def drop_undeclared_roles(
    cluster: Cluster, cluster_role_declaration: ClusterRoleDeclaration
) -> DropRoleResult:
    """The cluster level again: a role can only be dropped after every catalog has
    taken back its privileges."""
    started_at = datetime.now(UTC)
    plan_summary: PlanSummary | None = None
    error: str | None = None
    try:
        with cluster.connect(catalog=_CATALOG_FOR_THE_CLUSTER) as connection:
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names, connection=connection
            )
            drop_role_plan = DropRolePlan.make(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            )
            plan_summary = drop_role_plan.summary()
            drop_role_plan.apply(connection=connection)
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("failed to drop roles of %s", cluster.name)
        error = failure_message(error=exception)
    return DropRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=plan_summary,
    )


def preview_cluster(store: Store, cluster: Cluster) -> Steps:
    """What reconcile_cluster would do now. Only reads the cluster, and records nothing."""
    cluster_declaration = store.get_cluster_declaration(cluster=cluster)
    cluster_role_declaration = cluster_declaration.cluster_role_declaration
    reconcile_cluster_role_result = _preview_roles(
        cluster=cluster, cluster_role_declaration=cluster_role_declaration
    )
    if not reconcile_cluster_role_result.success:
        return Steps(roles=reconcile_cluster_role_result, catalogs=(), cleanup=None)
    reconcile_catalog_results = tuple(
        _preview_catalog(
            cluster=cluster,
            cluster_role_declaration=cluster_role_declaration,
            catalog=catalog,
        )
        for catalog in cluster_declaration.catalogs
    )
    drop_role_result = _preview_drops(
        cluster=cluster,
        cluster_role_declaration=cluster_role_declaration,
        catalogs=cluster_declaration.catalogs,
    )
    return Steps(
        roles=reconcile_cluster_role_result,
        catalogs=reconcile_catalog_results,
        cleanup=drop_role_result,
    )


def _preview_roles(
    cluster: Cluster, cluster_role_declaration: ClusterRoleDeclaration
) -> ReconcileClusterRoleResult:
    started_at = datetime.now(UTC)
    plan_summary: PlanSummary | None = None
    error: str | None = None
    try:
        with cluster.connect(catalog=_CATALOG_FOR_THE_CLUSTER) as connection:
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names, connection=connection
            )
            cluster_role_plan = ClusterRolePlan.make(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            )
            plan_summary = cluster_role_plan.summary()
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("failed to plan the roles of %s", cluster.name)
        error = failure_message(error=exception)
    return ReconcileClusterRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=plan_summary,
    )


def _preview_catalog(
    cluster: Cluster, cluster_role_declaration: ClusterRoleDeclaration, catalog: Catalog
) -> ReconcileCatalogResult:
    started_at = datetime.now(UTC)
    plan_summary: PlanSummary | None = None
    error: str | None = None
    try:
        with cluster.connect(catalog=catalog.name) as connection:
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names, connection=connection
            )
            catalog_state = read_catalog_state(
                names=cluster_role_declaration.role_names, connection=connection
            )
            catalog_plan = CatalogPlan.make(
                cluster_role_declaration=cluster_role_declaration,
                catalog=catalog,
                cluster_state=cluster_state,
                catalog_state=catalog_state,
            )
            plan_summary = catalog_plan.summary()
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("failed to plan catalog %s of %s", catalog.name, cluster.name)
        error = failure_message(error=exception)
    return ReconcileCatalogResult(
        catalog=catalog.name,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=plan_summary,
    )


def _preview_drops(
    cluster: Cluster,
    cluster_role_declaration: ClusterRoleDeclaration,
    catalogs: Collection[Catalog],
) -> DropRoleResult:
    started_at = datetime.now(UTC)
    plan_summary: PlanSummary | None = None
    error: str | None = None
    try:
        with cluster.connect(catalog=_CATALOG_FOR_THE_CLUSTER) as connection:
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names, connection=connection
            )
            drop_role_plan = DropRolePlan.make(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
                # They have taken back nothing yet.
                cleared_catalogs=[catalog.name for catalog in catalogs],
            )
            plan_summary = drop_role_plan.summary()
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("failed to plan the dropped roles of %s", cluster.name)
        error = failure_message(error=exception)
    return DropRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=plan_summary,
    )
