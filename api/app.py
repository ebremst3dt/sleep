"""What the web app talks to. Start it with: uvicorn api.app:app

Both connections take what they are not given here from the libpq environment
variables, such as PGUSER and PGPASSWORD. The one to the store also takes its
host, port and catalog from them. The one to a managed cluster goes to the host
and port that are stored for it, or uses its URI: see store.clusters_file.
"""

from __future__ import annotations
import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
import logging
from fastapi import FastAPI, HTTPException
import psycopg
from config import Config
from logs import setup_logging
from postgres.cluster import Cluster
from postgres.role import Role, RoleName
from reconciling.apply import apply_plan, failure_message
from reconciling.planning.plan import Plan
from reconciling.planning.summary import DryRun, PlanSummary
from reconciling.reading.read import read_cluster_state
from reconciling.reconcile import (
    reconcile_cluster,
    reconcile_platform,
    record_unreachable_cluster,
)
from store.clusters_file import managed_cluster, managed_clusters
from store.declaration import Platform, ClusterSettings
from store.runs import Pulse, Run
from store.store import Store

logger = logging.getLogger(__name__)


# How often the timers of the clusters are looked at.
_SECONDS_BETWEEN_CHECKS = 60


def _pulse_due_clusters() -> None:
    # The config is made each time, because the platform's name can change.
    with Store.connect(config=Config()) as store:
        reconcile_platform(store=store, clusters=managed_clusters(store=store))


async def _pulse_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(_pulse_due_clusters)
        except Exception:
            # Such as a store that cannot be reached: try again at the next check.
            logger.exception("pulsing the clusters that were due failed")
        await asyncio.sleep(_SECONDS_BETWEEN_CHECKS)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncGenerator[None]:
    setup_logging(config=Config())
    pulsing = asyncio.create_task(_pulse_forever())
    yield
    pulsing.cancel()
    with suppress(asyncio.CancelledError):
        await pulsing


app = FastAPI(title="rolekeeper", lifespan=_lifespan)


def _cluster_settings(store: Store, name: str) -> ClusterSettings:
    for settings in store.all_settings():
        if settings.name == name:
            return settings
    raise HTTPException(
        404, f"platform {store.config.platform_name!r} has no cluster named {name!r}"
    )


def _managed_cluster(store: Store, name: str) -> Cluster:
    _cluster_settings(store=store, name=name)
    try:
        return managed_cluster(store=store, name=name)
    except (OSError, LookupError, ValueError) as error:
        raise HTTPException(409, str(error)) from error


@app.get("/platform")
def get_platform() -> Platform:
    with Store.connect(config=Config()) as store:
        return store.platform()


@app.get("/clusters")
def list_clusters() -> list[ClusterSettings]:
    with Store.connect(config=Config()) as store:
        return store.all_settings()


@app.put("/clusters/{cluster_name}/apply-changes")
def put_apply_changes(cluster_name: str, apply: bool) -> ClusterSettings:
    """Whether a pulse applies the plan it makes for the cluster, or only records
    it. A cluster starts with it off."""
    config = Config()
    with Store.connect(config=config) as store:
        if not store.set_apply_changes(
            cluster=cluster_name,
            apply=apply,
        ):
            raise HTTPException(
                404,
                f"platform {config.platform_name!r} has no cluster named "
                f"{cluster_name!r}",
            )
        return _cluster_settings(store=store, name=cluster_name)


@app.put("/clusters/{cluster_name}/pulse-interval")
def put_pulse_interval(
    cluster_name: str, minutes: int | None = None
) -> ClusterSettings:
    """How many minutes pass between two pulses of the cluster: from 5 to 1440.
    Without minutes the timer is turned off for it."""
    config = Config()
    with Store.connect(config=config) as store:
        try:
            found = store.set_pulse_minutes(
                cluster=cluster_name,
                minutes=minutes,
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if not found:
            raise HTTPException(
                404,
                f"platform {config.platform_name!r} has no cluster named "
                f"{cluster_name!r}",
            )
        return _cluster_settings(store=store, name=cluster_name)


@app.get(
    "/clusters/{cluster_name}/roles",
    response_model_exclude={"__all__": {"hashed_password"}},
)
def list_roles(cluster_name: str) -> list[Role]:
    """The roles that are declared for the cluster, by name. Without their password
    hashes."""
    config = Config()
    with Store.connect(config=config) as store:
        _cluster_settings(store=store, name=cluster_name)
        return list(store.roles(cluster=cluster_name))


@app.put(
    "/clusters/{cluster_name}/roles/{role_name}",
    response_model_exclude={"hashed_password"},
)
def put_role(cluster_name: str, role_name: str, role: Role) -> Role:
    """Declares the role, or replaces what is declared for it. A field that is left
    out gets its default. Only the store is changed: the cluster gets it at its next
    reconcile. The password stays as it is and cannot be set here."""
    if role.name != role_name:
        raise HTTPException(422, f"the role is named {role.name!r}, not {role_name!r}")
    _save_roles(cluster_name=cluster_name, roles=[role])
    return role


@app.put(
    "/clusters/{cluster_name}/roles",
    response_model_exclude={"__all__": {"hashed_password"}},
)
def put_roles(cluster_name: str, roles: list[Role]) -> list[Role]:
    """The same as for one role, for several at once: all of them are saved, or none.
    Roles that are not given are left alone."""
    _save_roles(cluster_name=cluster_name, roles=roles)
    return roles


def _save_roles(cluster_name: str, roles: list[Role]) -> None:
    if any(role.hashed_password is not None for role in roles):
        raise HTTPException(422, "hashed_password cannot be set here")
    with Store.connect(config=Config()) as store:
        try:
            store.save_roles(
                cluster=cluster_name,
                roles=roles,
            )
        except LookupError as error:
            raise HTTPException(404, str(error)) from error
        except (psycopg.DataError, TypeError, ValueError) as error:
            raise HTTPException(409, str(error)) from error


@app.delete("/clusters/{cluster_name}/roles/{role_name}", status_code=204)
def remove_role(cluster_name: str, role_name: str) -> None:
    """Takes the role out of the declaration, with its memberships and grants. The
    cluster's own role is dropped at its next reconcile."""
    with Store.connect(config=Config()) as store:
        try:
            store.delete_role(
                cluster=cluster_name,
                name=RoleName(role_name),
            )
        except LookupError as error:
            raise HTTPException(404, str(error)) from error
        except ValueError as error:
            raise HTTPException(409, str(error)) from error


@app.post("/clusters/{cluster_name}/pulses")
def pulse_now(cluster_name: str) -> list[Run]:
    """Runs one pulse of the cluster now, whatever its timer says, and returns its
    runs."""
    with Store.connect(config=Config()) as store:
        _cluster_settings(store=store, name=cluster_name)
        try:
            cluster = managed_cluster(store=store, name=cluster_name)
        except (OSError, LookupError, ValueError) as error:
            pulse = record_unreachable_cluster(
                store=store, cluster=cluster_name, error=error
            )
        else:
            pulse = reconcile_cluster(store=store, cluster=cluster)
        return store.runs(limit=1000, pulse=pulse.id)


@app.get("/clusters/{cluster_name}/catalogs/{catalog}/plan")
def plan_catalog(cluster_name: str, catalog: str) -> PlanSummary:
    """What the next reconcile of that catalog would do. Changes nothing: the
    cluster is only read."""
    with Store.connect(config=Config()) as store:
        cluster = _managed_cluster(store=store, name=cluster_name)
        with cluster.connect(catalog=catalog) as connection:
            plan = _plan(store=store, cluster=cluster, connection=connection)
    return PlanSummary.of(plan=plan)


@app.post("/clusters/{cluster_name}/catalogs/{catalog}/dry-run")
def dry_run_catalog(cluster_name: str, catalog: str) -> DryRun:
    """Makes the plan for that catalog, runs its changes and rolls them back, which
    proves that they work in this cluster without changing it. While it runs it
    holds the same locks as a real apply. It is not recorded as a run."""
    with Store.connect(config=Config()) as store:
        cluster = _managed_cluster(store=store, name=cluster_name)
        with cluster.connect(catalog=catalog) as connection:
            plan = _plan(store=store, cluster=cluster, connection=connection)
            try:
                apply_plan(plan=plan, connection=connection, dry_run=True)
            except psycopg.Error as error:
                return DryRun(
                    plan=PlanSummary.of(plan=plan), error=failure_message(error=error)
                )
    return DryRun(plan=PlanSummary.of(plan=plan), error=None)


def _plan(store: Store, cluster: Cluster, connection: psycopg.Connection) -> Plan:
    try:
        declaration = store.declaration(cluster=cluster)
        state = read_cluster_state(names=declaration.role_names, connection=connection)
        return Plan.make(declaration=declaration, state=state)
    except (TypeError, ValueError) as error:
        # What is stored breaks a rule, or the plan could not work.
        raise HTTPException(409, str(error)) from error


@app.get("/pulses")
def list_pulses(cluster: str | None = None, limit: int = 50) -> list[Pulse]:
    """The latest first. Only those of one cluster, when given."""
    with Store.connect(config=Config()) as store:
        return store.pulses(
            limit=limit,
            cluster=cluster,
        )


@app.get("/runs")
def list_runs(
    cluster: str | None = None, pulse: int | None = None, limit: int = 50
) -> list[Run]:
    """The latest first. Only those of one cluster, or of one pulse, when given."""
    with Store.connect(config=Config()) as store:
        return store.runs(
            limit=limit,
            cluster=cluster,
            pulse=pulse,
        )
