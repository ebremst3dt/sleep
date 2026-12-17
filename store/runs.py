from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pydantic import TypeAdapter
from reconciling.planning.summary import PlanSummary

# How the plan of a run is stored.
PLAN_JSON = TypeAdapter(PlanSummary)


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
