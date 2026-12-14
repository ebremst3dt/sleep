"""What the web app talks to. Start it with: uvicorn api.app:app

Both connections take what they are not given here from the libpq environment
variables, such as PGUSER and PGPASSWORD. The one to the store also takes its
host, port and catalog from them. The one to a managed cluster goes to the host
and port that are stored for it.
"""

from __future__ import annotations
import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
import logging
from fastapi import FastAPI, HTTPException
import psycopg
from api.loop import reconcile_cluster, reconcile_platform
from config import Config
from logs import setup_logging
from reconcile.apply import apply_plan, failure_message
from reconcile.planning.plan import Plan
from reconcile.planning.summary import DryRun, PlanSummary
from reconcile.reading.read import read_cluster_state
from store.declaration import (
    Platform,
    StoredCluster,
    load_existing_cluster,
    set_apply_changes,
    set_pulse_minutes,
    stored_clusters,
    stored_platform,
)
from store.runs import Pulse, Run, pulses, runs

logger = logging.getLogger(__name__)


# How often the timers of the clusters are looked at.
_SECONDS_BETWEEN_CHECKS = 60


async def _pulse_forever(config: Config) -> None:
    while True:
        try:
            await asyncio.to_thread(reconcile_platform, config)
        except Exception:
            # Such as a store that cannot be reached: try again at the next check.
            logger.exception("pulsing the clusters that were due failed")
        await asyncio.sleep(_SECONDS_BETWEEN_CHECKS)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncGenerator[None]:
    config = Config()
    setup_logging(config)
    pulsing = asyncio.create_task(_pulse_forever(config))
    yield
    pulsing.cancel()
    with suppress(asyncio.CancelledError):
        await pulsing


app = FastAPI(title="sleep", lifespan=_lifespan)


def _stored_cluster(
    store_connection: psycopg.Connection, config: Config, name: str
) -> StoredCluster:
    for stored in stored_clusters(store_connection, config):
        if stored.name == name:
            return stored
    raise HTTPException(
        404, f"platform {config.platform_name!r} has no cluster named {name!r}"
    )


@app.get("/platform")
def get_platform() -> Platform:
    with psycopg.connect() as store_connection:
        return stored_platform(store_connection, Config())


@app.get("/clusters")
def list_clusters() -> list[StoredCluster]:
    with psycopg.connect() as store_connection:
        return stored_clusters(store_connection, Config())


@app.put("/clusters/{cluster_name}/apply-changes")
def put_apply_changes(cluster_name: str, apply: bool) -> StoredCluster:
    """Whether a pulse applies the plan it makes for the cluster, or only records
    it. A cluster starts with it off."""
    config = Config()
    with psycopg.connect() as store_connection:
        if not set_apply_changes(store_connection, config, cluster_name, apply):
            raise HTTPException(
                404,
                f"platform {config.platform_name!r} has no cluster named "
                f"{cluster_name!r}",
            )
        return _stored_cluster(store_connection, config, cluster_name)


@app.put("/clusters/{cluster_name}/pulse-interval")
def put_pulse_interval(cluster_name: str, minutes: int | None = None) -> StoredCluster:
    """How many minutes pass between two pulses of the cluster: from 5 to 1440.
    Without minutes the timer is turned off for it."""
    config = Config()
    with psycopg.connect() as store_connection:
        try:
            found = set_pulse_minutes(store_connection, config, cluster_name, minutes)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if not found:
            raise HTTPException(
                404,
                f"platform {config.platform_name!r} has no cluster named "
                f"{cluster_name!r}",
            )
        return _stored_cluster(store_connection, config, cluster_name)


@app.post("/clusters/{cluster_name}/pulses")
def pulse_now(cluster_name: str) -> list[Run]:
    """Runs one pulse of the cluster now, whatever its timer says, and returns its
    runs."""
    config = Config()
    with psycopg.connect() as store_connection:
        stored = _stored_cluster(store_connection, config, cluster_name)
        pulse = reconcile_cluster(store_connection, config, stored)
        return runs(store_connection, config, limit=1000, pulse=pulse.id)


@app.get("/clusters/{cluster_name}/catalogs/{catalog}/plan")
def plan_catalog(cluster_name: str, catalog: str) -> PlanSummary:
    """What the next reconcile of that catalog would do. Changes nothing: the
    cluster is only read."""
    config = Config()
    with psycopg.connect() as store_connection:
        address = _stored_cluster(store_connection, config, cluster_name)
        with psycopg.connect(
            host=address.host, port=address.port, dbname=catalog
        ) as cluster_connection:
            plan = _plan(store_connection, config, cluster_name, cluster_connection)
    return PlanSummary.of(plan)


@app.post("/clusters/{cluster_name}/catalogs/{catalog}/dry-run")
def dry_run_catalog(cluster_name: str, catalog: str) -> DryRun:
    """Makes the plan for that catalog, runs its changes and rolls them back, which
    proves that they work in this cluster without changing it. While it runs it
    holds the same locks as a real apply. It is not recorded as a run."""
    config = Config()
    with psycopg.connect() as store_connection:
        address = _stored_cluster(store_connection, config, cluster_name)
        with psycopg.connect(
            host=address.host, port=address.port, dbname=catalog
        ) as cluster_connection:
            plan = _plan(store_connection, config, cluster_name, cluster_connection)
            try:
                apply_plan(plan, cluster_connection, dry_run=True)
            except psycopg.Error as error:
                return DryRun(PlanSummary.of(plan), failure_message(error))
    return DryRun(PlanSummary.of(plan), None)


def _plan(
    store_connection: psycopg.Connection,
    config: Config,
    cluster_name: str,
    cluster_connection: psycopg.Connection,
) -> Plan:
    try:
        cluster = load_existing_cluster(
            store_connection, cluster_name, config, cluster_connection
        )
        state = read_cluster_state(config, cluster_connection)
        return Plan.make(cluster, state)
    except (TypeError, ValueError) as error:
        # What is stored breaks a rule, or the plan could not work.
        raise HTTPException(409, str(error)) from error


@app.get("/pulses")
def list_pulses(cluster: str | None = None, limit: int = 50) -> list[Pulse]:
    """The latest first. Only those of one cluster, when given."""
    with psycopg.connect() as store_connection:
        return pulses(store_connection, Config(), limit, cluster)


@app.get("/runs")
def list_runs(
    cluster: str | None = None, pulse: int | None = None, limit: int = 50
) -> list[Run]:
    """The latest first. Only those of one cluster, or of one pulse, when given."""
    with psycopg.connect() as store_connection:
        return runs(store_connection, Config(), limit, cluster, pulse)
