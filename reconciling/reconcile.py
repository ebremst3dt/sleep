from __future__ import annotations
from datetime import UTC, datetime
import logging
from collections.abc import Collection
import psycopg
from postgres.cluster import Cluster
from reconciling.apply import apply_plan, failure_message
from reconciling.planning.plan import Plan
from reconciling.planning.summary import PlanSummary
from reconciling.reading.read import read_cluster_state
from store.runs import Pulse, RunOutcome
from store.store import Store

logger = logging.getLogger(__name__)

# The catalog to connect to for a cluster that declares none: its roles and
# memberships are still reconciled.
_CATALOG_WITHOUT_DECLARATION = "postgres"


def reconcile_platform(store: Store, clusters: Collection[Cluster]) -> None:
    """Reconciles each of these clusters whose timer says it is time: see
    store.store.Store.is_due_for_reconciliation. One that is not in the store is added
    to it first. One that is in the store and not given is left alone. Commits what it
    stores."""
    store.track_clusters(clusters=clusters)
    store.commit()
    for cluster in clusters:
        if store.is_due_for_reconciliation(cluster=cluster):
            reconcile_cluster(store=store, cluster=cluster)


def reconcile_cluster(store: Store, cluster: Cluster) -> Pulse:
    """One pulse: reconciles each catalog that is declared for the cluster, and
    records each as a run. The plan is applied only when the cluster's
    apply_changes is set. A run that fails is recorded with its error, and the
    pulse goes on with the next. Commits what it records, and returns the finished
    pulse.
    """
    apply_changes = store.settings(cluster=cluster).apply_changes
    pulse = store.start_pulse(cluster=cluster.name)
    store.commit()
    logger.info("pulse %d of cluster %s started", pulse.id, cluster.name)
    for catalog in _catalogs(store=store, cluster=cluster.name):
        reconcile_catalog(
            store=store,
            cluster=cluster,
            catalog=catalog,
            pulse=pulse,
            apply_changes=apply_changes,
        )
        store.commit()
    pulse = store.finish_pulse(pulse=pulse)
    store.commit()
    logger.info("pulse %d of cluster %s finished", pulse.id, cluster.name)
    return pulse


def record_unreachable_cluster(store: Store, cluster: str, error: Exception) -> Pulse:
    """A pulse of which every run failed with this error, for a cluster that there is no
    way to connect to. Commits it."""
    logger.error("cluster %s cannot be reconciled: %s", cluster, error)
    pulse = store.start_pulse(cluster=cluster)
    for catalog in _catalogs(store=store, cluster=cluster):
        store.record_run(
            pulse=pulse,
            catalog=catalog,
            started_at=pulse.started_at,
            outcome=RunOutcome.FAILED,
            error=failure_message(error=error),
            plan=None,
        )
    pulse = store.finish_pulse(pulse=pulse)
    store.commit()
    return pulse


def _catalogs(store: Store, cluster: str) -> list[str]:
    return store.catalogs(cluster=cluster) or [_CATALOG_WITHOUT_DECLARATION]


def reconcile_catalog(
    store: Store, cluster: Cluster, catalog: str, pulse: Pulse, apply_changes: bool
) -> None:
    """One run: reads the catalog, makes the plan, applies it or only previews it,
    and records how it went."""
    started_at = datetime.now(UTC)
    summary: PlanSummary | None = None
    error: str | None = None
    outcome = RunOutcome.FAILED
    try:
        with cluster.connect(catalog=catalog) as connection:
            declaration = store.declaration(cluster=cluster)
            state = read_cluster_state(
                names=declaration.role_names, connection=connection
            )
            plan = Plan.make(declaration=declaration, state=state)
            summary = PlanSummary.of(plan=plan)
            if apply_changes:
                apply_plan(plan=plan, connection=connection)
                outcome = RunOutcome.APPLIED
            else:
                outcome = RunOutcome.PREVIEWED
    except (psycopg.Error, OSError, LookupError, TypeError, ValueError) as failure:
        logger.exception("reconciling %s, catalog %s, failed", cluster.name, catalog)
        error = failure_message(error=failure)
        outcome = RunOutcome.FAILED
        # A failed statement leaves the store's transaction unusable only when it
        # was the store's; rolling back is harmless otherwise.
        store.rollback()
    store.record_run(
        pulse=pulse,
        catalog=catalog,
        started_at=started_at,
        outcome=outcome,
        error=error,
        plan=summary,
    )
