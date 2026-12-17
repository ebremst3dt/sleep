from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
import psycopg
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter
from config import Config
from reconciling.planning.summary import PlanSummary
from store.declaration import in_schema

_PLAN_JSON = TypeAdapter(PlanSummary)


class RunOutcome(StrEnum):
    """No PostgreSQL equivalent: how a run ended."""

    APPLIED = "applied"  # the plan's changes were committed
    PREVIEWED = (
        "previewed"  # the plan was only recorded: see the cluster's apply_changes
    )
    FAILED = "failed"  # nothing was changed


@dataclass(frozen=True)
class Pulse:
    """No PostgreSQL equivalent: one time the app reconciled a cluster: every catalog
    that is declared for it."""

    id: int
    cluster: str  # the app's own name for the cluster
    started_at: datetime
    finished_at: datetime | None  # None = still running, or the app stopped in it


@dataclass(frozen=True)
class Run:
    """No PostgreSQL equivalent: one reconcile of one catalog of the pulse's
    cluster."""

    id: int
    pulse: int  # the id of the pulse
    cluster: str  # the app's own name for the pulse's cluster
    catalog: str  # datname: the catalog that was connected to
    started_at: datetime
    finished_at: datetime
    outcome: RunOutcome
    error: str | None  # why it failed. None = it did not.
    plan: PlanSummary | None  # None = it failed before there was a plan


def due_clusters(store_connection: psycopg.Connection, config: Config) -> list[str]:
    """The names of the platform's clusters whose timer is on and whose latest pulse started at
    least their pulse_minutes ago, or that never had one."""
    rows = store_connection.execute(
        in_schema(
            config=config,
            query="""
            SELECT name
            FROM {schema}.cluster AS cluster
            WHERE platform = %s
                AND pulse_minutes IS NOT NULL
                AND NOT EXISTS (
                    SELECT
                    FROM {schema}.pulse AS pulse
                    WHERE pulse.cluster = cluster.name
                        AND pulse.started_at
                            > clock_timestamp() - make_interval(mins => pulse_minutes)
                )
            ORDER BY name
            """,
        ),
        (config.platform_name,),
    )
    return [name for (name,) in rows]


def start_pulse(
    store_connection: psycopg.Connection, config: Config, cluster: str
) -> Pulse:
    """The new pulse, which is not finished. Does not commit."""
    row = store_connection.execute(
        in_schema(
            config=config,
            query="INSERT INTO {schema}.pulse (cluster) VALUES (%s) "
            "RETURNING id, cluster, started_at, finished_at",
        ),
        (cluster,),
    ).fetchone()
    if row is None:
        raise RuntimeError("the new pulse was not returned")
    return Pulse(*row)


def finish_pulse(
    store_connection: psycopg.Connection, config: Config, pulse: Pulse
) -> Pulse:
    """The pulse with the time it finished, which is now. Does not commit."""
    row = store_connection.execute(
        in_schema(
            config=config,
            query="UPDATE {schema}.pulse SET finished_at = clock_timestamp() WHERE id = %s "
            "RETURNING id, cluster, started_at, finished_at",
        ),
        (pulse.id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"pulse {pulse.id} is not stored")
    return Pulse(*row)


def record_run(
    store_connection: psycopg.Connection,
    config: Config,
    pulse: Pulse,
    catalog: str,
    started_at: datetime,
    outcome: RunOutcome,
    error: str | None,
    plan: PlanSummary | None,
) -> None:
    """The run finished now. Does not commit."""
    plan_json = (
        None if plan is None else Jsonb(_PLAN_JSON.dump_python(plan, mode="json"))
    )
    store_connection.execute(
        in_schema(
            config=config,
            query="""
            INSERT INTO {schema}.run (
                pulse, catalog, started_at, finished_at, outcome, error, plan
            )
            VALUES (%s, %s, %s, clock_timestamp(), %s, %s, %s)
            """,
        ),
        (pulse.id, catalog, started_at, outcome, error, plan_json),
    )


def pulses(
    store_connection: psycopg.Connection,
    config: Config,
    limit: int,
    cluster: str | None = None,
) -> list[Pulse]:
    """The platform's pulses, the latest first. Only those of one cluster, when
    given."""
    rows = store_connection.execute(
        in_schema(
            config=config,
            query="""
            SELECT pulse.id, pulse.cluster, pulse.started_at, pulse.finished_at
            FROM {schema}.pulse AS pulse
            JOIN {schema}.cluster AS cluster ON cluster.name = pulse.cluster
            WHERE cluster.platform = %s AND (%s::text IS NULL OR pulse.cluster = %s)
            ORDER BY pulse.id DESC
            LIMIT %s
            """,
        ),
        (config.platform_name, cluster, cluster, limit),
    )
    return [
        Pulse(id=id, cluster=of_cluster, started_at=started_at, finished_at=finished_at)
        for id, of_cluster, started_at, finished_at in rows
    ]


def runs(
    store_connection: psycopg.Connection,
    config: Config,
    limit: int,
    cluster: str | None = None,
    pulse: int | None = None,
) -> list[Run]:
    """The platform's runs, the latest first. Only those of one cluster, or of one
    pulse, when given."""
    rows = store_connection.execute(
        in_schema(
            config=config,
            query="""
            SELECT
                run.id, run.pulse, pulse.cluster, run.catalog, run.started_at,
                run.finished_at, run.outcome, run.error, run.plan
            FROM {schema}.run AS run
            JOIN {schema}.pulse AS pulse ON pulse.id = run.pulse
            JOIN {schema}.cluster AS cluster ON cluster.name = pulse.cluster
            WHERE cluster.platform = %s
                AND (%s::text IS NULL OR pulse.cluster = %s)
                AND (%s::bigint IS NULL OR run.pulse = %s)
            ORDER BY run.id DESC
            LIMIT %s
            """,
        ),
        (config.platform_name, cluster, cluster, pulse, pulse, limit),
    )
    return [
        Run(
            id=id,
            pulse=in_pulse,
            cluster=of_cluster,
            catalog=catalog,
            started_at=started_at,
            finished_at=finished_at,
            outcome=RunOutcome(value=outcome),
            error=error,
            plan=None if plan is None else _PLAN_JSON.validate_python(plan),
        )
        for (
            id,
            in_pulse,
            of_cluster,
            catalog,
            started_at,
            finished_at,
            outcome,
            error,
            plan,
        ) in rows
    ]
