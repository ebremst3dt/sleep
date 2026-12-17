from __future__ import annotations
from datetime import UTC, datetime
import logging
import psycopg
from config import Config
from reconciling.apply import apply_plan, failure_message
from reconciling.planning.plan import Plan
from reconciling.planning.summary import PlanSummary
from reconciling.reading.read import read_cluster_state
from store.cluster_file import add_listed_clusters, connect_to_cluster, is_listed
from store.declaration import (
    StoredCluster,
    load_existing_cluster,
    stored_catalogs,
    stored_clusters,
)
from store.runs import (
    Pulse,
    RunOutcome,
    due_clusters,
    finish_pulse,
    record_run,
    start_pulse,
)

logger = logging.getLogger(__name__)

# The catalog to connect to for a cluster that declares none: its roles and
# memberships are still reconciled.
_CATALOG_WITHOUT_DECLARATION = "postgres"


def reconcile_platform(config: Config) -> None:
    """The platform is every cluster in the store. Reconciles each cluster whose
    timer says it is time: see store.runs.due_clusters. A cluster whose timer is
    off is left out, and so is one that was taken out of the clusters file. One that is
    new in that file is added first."""
    with psycopg.connect() as store_connection:
        add_listed_clusters(store_connection=store_connection, config=config)
        store_connection.commit()
        due = due_clusters(store_connection=store_connection, config=config)
        for stored in stored_clusters(store_connection=store_connection, config=config):
            if stored.name in due and is_listed(config=config, cluster=stored.name):
                reconcile_cluster(
                    store_connection=store_connection, config=config, stored=stored
                )


def reconcile_cluster(
    store_connection: psycopg.Connection, config: Config, stored: StoredCluster
) -> Pulse:
    """One pulse: reconciles each catalog that is declared for the cluster, and
    records each as a run. The plan is applied only when the cluster's
    apply_changes is set. A run that fails is recorded with its error, and the
    pulse goes on with the next. Commits what it records, and returns the finished
    pulse.
    """
    pulse = start_pulse(
        store_connection=store_connection, config=config, cluster=stored.name
    )
    store_connection.commit()
    logger.info("pulse %d of cluster %s started", pulse.id, stored.name)
    catalogs = stored_catalogs(
        store_connection=store_connection, config=config, cluster=stored.name
    )
    for catalog in catalogs or [_CATALOG_WITHOUT_DECLARATION]:
        reconcile_catalog(
            store_connection=store_connection,
            config=config,
            pulse=pulse,
            stored=stored,
            catalog=catalog,
        )
        store_connection.commit()
    pulse = finish_pulse(store_connection=store_connection, config=config, pulse=pulse)
    store_connection.commit()
    logger.info("pulse %d of cluster %s finished", pulse.id, stored.name)
    return pulse


def reconcile_catalog(
    store_connection: psycopg.Connection,
    config: Config,
    pulse: Pulse,
    stored: StoredCluster,
    catalog: str,
) -> None:
    """One run: reads the catalog, makes the plan, applies it or only previews it,
    and records how it went."""
    started_at = datetime.now(UTC)
    summary: PlanSummary | None = None
    error: str | None = None
    outcome = RunOutcome.FAILED
    try:
        with connect_to_cluster(
            config=config, stored=stored, catalog=catalog
        ) as cluster_connection:
            cluster = load_existing_cluster(
                store_connection=store_connection,
                name=stored.name,
                config=config,
                cluster_connection=cluster_connection,
            )
            state = read_cluster_state(
                names=cluster.role_names, connection=cluster_connection
            )
            plan = Plan.make(cluster=cluster, state=state)
            summary = PlanSummary.of(plan=plan)
            if stored.apply_changes:
                apply_plan(plan=plan, connection=cluster_connection)
                outcome = RunOutcome.APPLIED
            else:
                outcome = RunOutcome.PREVIEWED
    except (psycopg.Error, OSError, LookupError, TypeError, ValueError) as failure:
        logger.exception("reconciling %s, catalog %s, failed", stored.name, catalog)
        error = failure_message(error=failure)
        outcome = RunOutcome.FAILED
        # A failed statement leaves the store's transaction unusable only when it
        # was the store's; rolling back is harmless otherwise.
        store_connection.rollback()
    record_run(
        store_connection=store_connection,
        config=config,
        pulse=pulse,
        catalog=catalog,
        started_at=started_at,
        outcome=outcome,
        error=error,
        plan=summary,
    )
