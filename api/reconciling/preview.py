"""What api.reconciling.reconcile would do, without doing it: the same steps and plans, and
nothing is applied. A step that changes there has to change here too."""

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
from api.reconciling.reconcile import CATALOG_FOR_THE_CLUSTER
from api.reconciling.writing.apply import failure_message
from api.storing.results import (
    DropRoleResult,
    ReconcileCatalogResult,
    ReconcileClusterRoleResult,
    PreviewClusterResult,
)
from api.storing.store import Store
from shared.postgres.catalog import Catalog
from shared.role_names import RoleNames

logger = logging.getLogger(__name__)


def preview_cluster(store: Store, cluster: Cluster) -> PreviewClusterResult:
    """What reconcile_cluster would do now. Only reads the cluster, and records nothing."""
    cluster_declaration = store.get_cluster_declaration(cluster=cluster)
    cluster_role_declaration = cluster_declaration.cluster_role_declaration
    reconcile_cluster_role_result = _preview_roles(
        cluster=cluster, cluster_role_declaration=cluster_role_declaration
    )
    if not reconcile_cluster_role_result.success:
        return PreviewClusterResult(
            roles=reconcile_cluster_role_result, catalogs=(), cleanup=None
        )
    reconcile_catalog_results = tuple(
        _preview_catalog(
            cluster=cluster,
            catalog=catalog,
            role_names=cluster_role_declaration.role_names,
            postgres_version=cluster_role_declaration.config.postgres_version,
        )
        for catalog in cluster_declaration.catalogs
    )
    drop_role_result = _preview_drops(
        cluster=cluster,
        cluster_role_declaration=cluster_role_declaration,
        catalogs=cluster_declaration.catalogs,
    )
    return PreviewClusterResult(
        roles=reconcile_cluster_role_result,
        catalogs=reconcile_catalog_results,
        cleanup=drop_role_result,
    )


def _preview_roles(
    cluster: Cluster, cluster_role_declaration: ClusterRoleDeclaration
) -> ReconcileClusterRoleResult:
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
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("failed to plan the roles of %s", cluster.name)
        error = failure_message(error=exception)
    return ReconcileClusterRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=cluster_role_plan_summary,
    )


def _preview_catalog(
    cluster: Cluster, catalog: Catalog, role_names: RoleNames, postgres_version: int
) -> ReconcileCatalogResult:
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
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("failed to plan catalog %s of %s", catalog.name, cluster.name)
        error = failure_message(error=exception)
    return ReconcileCatalogResult(
        catalog=catalog.name,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=catalog_plan_summary,
    )


def _preview_drops(
    cluster: Cluster,
    cluster_role_declaration: ClusterRoleDeclaration,
    catalogs: tuple[Catalog, ...],
) -> DropRoleResult:
    started_at = datetime.now(UTC)
    plan_summaries: list[PlanSummary] = []
    error: str | None = None
    try:
        with cluster.connect(catalog=CATALOG_FOR_THE_CLUSTER) as connection:
            cluster_state = read_cluster_state(
                names=cluster_role_declaration.role_names,
                postgres_version=cluster_role_declaration.config.postgres_version,
                connection=connection,
            )
        cleared_catalogs = catalogs_to_clear(
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
            catalogs=catalogs,
        )
        for catalog in cleared_catalogs:
            with cluster.connect(catalog=catalog) as connection:
                revoke_all_plan = RevokeAllPlan.make(
                    catalog=catalog,
                    cluster_role_declaration=cluster_role_declaration,
                    cluster_state=read_cluster_state(
                        names=cluster_role_declaration.role_names,
                        postgres_version=cluster_role_declaration.config.postgres_version,
                        connection=connection,
                    ),
                )
            plan_summaries.append(revoke_all_plan.summary())
        drop_role_plan = DropRolePlan.make(
            connected_catalog=CATALOG_FOR_THE_CLUSTER,
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
            # They have revoked nothing yet.
            cleared_catalogs=cleared_catalogs,
        )
        plan_summaries.append(drop_role_plan.summary())
    except (psycopg.Error, RuntimeError, ValueError) as exception:
        logger.exception("failed to plan the dropped roles of %s", cluster.name)
        error = failure_message(error=exception)
    return DropRoleResult(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        success=error is None,
        error=error,
        plan=joined_summary(summaries=plan_summaries),
    )
