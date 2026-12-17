from __future__ import annotations
from dataclasses import dataclass
from reconciling.planning.plan import (
    ChangeKind,
    OrphanedRole,
    Plan,
    PlanWarning,
    change_kind,
)


@dataclass(frozen=True)
class PlannedChange:
    """No PostgreSQL equivalent: one change of a plan, as it is stored and as the API
    returns it. Without
    its statements, which can hold a password hash."""

    kind: ChangeKind  # whether it adds, removes or alters
    description: str  # such as "create role slp_local_dev_human_bob"
    # current_database(): the catalog the change is in. None = it is to the
    # cluster's roles or memberships.
    catalog: str | None


@dataclass(frozen=True)
class PlanSummary:
    """No PostgreSQL equivalent: a Plan as it is stored with a step and as the API
    returns it. The changes are in the order they run in."""

    # Where the cluster that the plan is for was reached.
    host: str
    port: int
    # current_database(): the catalog the plan is for. None = it is for the cluster's
    # roles and memberships.
    catalog: str | None
    changes: tuple[PlannedChange, ...]
    # Undeclared roles that still own objects, for someone to decide about.
    orphaned_roles: tuple[OrphanedRole, ...]
    warnings: tuple[PlanWarning, ...]

    @classmethod
    def of(cls, plan: Plan) -> PlanSummary:
        return cls(
            host=plan.host,
            port=plan.port,
            catalog=plan.catalog,
            changes=tuple(
                PlannedChange(
                    kind=change_kind(change=change),
                    description=change.description,
                    catalog=plan.catalog,
                )
                for change in plan.changes
            ),
            orphaned_roles=plan.orphaned_roles,
            warnings=plan.warnings,
        )
