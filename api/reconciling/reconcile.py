from __future__ import annotations
from datetime import UTC, datetime
import logging
import psycopg
from api.cluster import Cluster, ClusterRoleDeclaration
from api.reconciling.planning.catalog_plan import CatalogPlan
from api.reconciling.planning.cluster_role_plan import ClusterRolePlan
from api.reconciling.planning.drop_role_plan import DropRolePlan
from api.reconciling.planning.plan import PlanSummary, joined_summary
from api.reconciling.planning.revoke_all_plan import RevokeAllPlan
from api.reconciling.planning.roles import catalogs_to_clear
from api.reconciling.reading.read import read_catalog_state, read_cluster_state
from api.reconciling.writing.apply import failure_message
from api.storing.clusters import get_clusters
from api.storing.results import (
    DropRoleResult,
    ReconcileCatalogResult,
    ReconcileClusterRoleResult,
    ReconcileClusterResult,
    ReconcilePlatformResult,
    RevokeAllPrivilegesResult,
)
from api.storing.store import Store
from shared.postgres.catalog import Catalog
from shared.role_names import RoleNames

logger = logging.getLogger(__name__)

# The catalog to connect to for what is not in any catalog: roles and memberships.
CATALOG_FOR_THE_CLUSTER = "postgres"


def reconcile_platform(store: Store) -> ReconcilePlatformResult:
    """Reconciles each cluster of api.storing.clusters.get_clusters whose timer says it is
    time: see api.storing.store.Store.cluster_due_for_reconcile. One that is not in the store is
    added to it first. One that is in the store and not in the clusters file is left
    alone. Commits what it stores.

    Raises what get_clusters does."""
    clusters = get_clusters(store=store)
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
    and last the roles that are not declared. Each plan is applied.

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
                    catalog=catalog,
                    role_names=cluster_role_declaration.role_names,
                    postgres_version=cluster_role_declaration.config.postgres_version,
                )
            )
        drop_role_result = drop_undeclared_roles(
            cluster=cluster,
            cluster_role_declaration=cluster_role_declaration,
            catalogs=cluster_declaration.catalogs,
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
    cluster_role_plan_summary: PlanSummary | None = None
    error: str | None = None

    try:
        with cluster.connect(catalog=CATALOG_FOR_THE_CLUSTER) as connection:
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names,
                postgres_version=cluster_role_declaration.config.postgres_version,
                connection=connection,
            )
            cluster_role_plan = ClusterRolePlan.make(
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            )
            cluster_role_plan_summary = cluster_role_plan.summary()
            cluster_role_plan.apply(connection=connection)
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("failed to reconcile the roles of %s", cluster.name)
        error = failure_message(error=exception)

    return ReconcileClusterRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=cluster_role_plan_summary,
    )


def reconcile_catalog(
    cluster: Cluster, catalog: Catalog, role_names: RoleNames, postgres_version: int
) -> ReconcileCatalogResult:
    """The catalog level: the privileges in one catalog, on it and on its schemas. The
    roles must be there already. A schema that is not there yet is skipped, with a
    warning."""
    started_at = datetime.now(UTC)
    catalog_plan_summary: PlanSummary | None = None
    error: str | None = None

    try:
        with cluster.connect(catalog=catalog.name) as connection:
            catalog_state = read_catalog_state(
                names=role_names,
                postgres_version=postgres_version,
                connection=connection,
            )
            catalog_plan = CatalogPlan.make(
                catalog=catalog,
                catalog_state=catalog_state,
                role_names=role_names,
            )
            catalog_plan_summary = catalog_plan.summary()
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
        plan=catalog_plan_summary,
    )


def drop_undeclared_roles(
    cluster: Cluster,
    cluster_role_declaration: ClusterRoleDeclaration,
    catalogs: tuple[Catalog, ...],
) -> DropRoleResult:
    """The roles that are no longer declared, which reconcile_cluster_roles has locked.
    Revokes their privileges in each of the catalogs where they have any, and then
    drops them.

    When a catalog fails the others go on, and a role that still has privileges there is
    not dropped."""
    started_at = datetime.now(UTC)
    plan_summaries: list[PlanSummary] = []
    errors: list[str] = []
    try:
        with cluster.connect(catalog=CATALOG_FOR_THE_CLUSTER) as connection:
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names,
                postgres_version=cluster_role_declaration.config.postgres_version,
                connection=connection,
            )
        for catalog_to_clear in catalogs_to_clear(
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
            catalogs=catalogs,
        ):
            revoke_all_privileges_result = revoke_all_privileges(
                cluster=cluster,
                cluster_role_declaration=cluster_role_declaration,
                catalog=catalog_to_clear,
            )
            if revoke_all_privileges_result.plan is not None:
                plan_summaries.append(revoke_all_privileges_result.plan)
            if revoke_all_privileges_result.error is not None:
                errors.append(
                    f"catalog {catalog_to_clear}: {revoke_all_privileges_result.error}"
                )

        with cluster.connect(catalog=CATALOG_FOR_THE_CLUSTER) as connection:
            # Again, to see which roles still have privileges somewhere.
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names,
                postgres_version=cluster_role_declaration.config.postgres_version,
                connection=connection,
            )
            drop_role_plan = DropRolePlan.make(
                connected_catalog=CATALOG_FOR_THE_CLUSTER,
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            )
            plan_summaries.append(drop_role_plan.summary())
            drop_role_plan.apply(connection=connection)

    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("failed to drop roles of %s", cluster.name)
        errors.append(failure_message(error=exception))

    return DropRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=not errors,
        error="; ".join(errors) if errors else None,
        plan=joined_summary(summaries=plan_summaries),
    )


def revoke_all_privileges(
    cluster: Cluster, cluster_role_declaration: ClusterRoleDeclaration, catalog: str
) -> RevokeAllPrivilegesResult:
    """The part of drop_undeclared_roles in one catalog: PostgreSQL only revokes
    privileges in the catalog that is connected to."""
    started_at = datetime.now(UTC)
    revoke_all_plan_summary: PlanSummary | None = None
    error: str | None = None

    try:
        with cluster.connect(catalog=catalog) as connection:
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names,
                postgres_version=cluster_role_declaration.config.postgres_version,
                connection=connection,
            )
            revoke_all_plan = RevokeAllPlan.make(
                catalog=catalog,
                cluster_role_declaration=cluster_role_declaration,
                cluster_state=cluster_state,
            )
            revoke_all_plan_summary = revoke_all_plan.summary()
            revoke_all_plan.apply(connection=connection)
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception(
            "failed to revoke privileges in catalog %s of %s", catalog, cluster.name
        )
        error = failure_message(error=exception)

    return RevokeAllPrivilegesResult(
        catalog=catalog,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=revoke_all_plan_summary,
    )
