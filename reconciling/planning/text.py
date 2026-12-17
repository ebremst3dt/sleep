"""Plans as text, for someone to read."""

from __future__ import annotations
from collections.abc import Sequence
from logs import Colour, coloured
from reconciling.change import LockOutRole
from reconciling.planning.plan import ChangeKind, OrphanedRole, Plan, change_kind

_CHANGE_COLOUR = {
    ChangeKind.ADD: Colour.GREEN,
    ChangeKind.REMOVE: Colour.RED,
    ChangeKind.ALTER: Colour.LIGHT_GREEN,
}


def plans_text(plans: Sequence[Plan], colour: bool = False) -> str:
    """The plans of one cluster, at least one: a section for the cluster, with the
    changes to roles and memberships, and indented under it one for each catalog, with
    the schemas, grants and revokes in it. A role that is dropped is in the cluster's
    section, although that runs after the catalogs.

    A change starts with + when it adds something, with - when it takes something away,
    and with ~ when it changes a role that stays. An orphaned role starts with !, and
    has what it owns under it.

    With colour, for a terminal: the cluster's heading is blue and a catalog's light
    blue, what is added is green, a change to a role that stays is light green, what is
    taken away is red, a warning is yellow and an orphaned role is pink.
    """
    # A host that is a directory is that of a socket on this machine.
    host = "localhost" if plans[0].host.startswith("/") else plans[0].host
    heading = f"Cluster {host}:{plans[0].port}"
    lines = [coloured(text=heading, colour=Colour.BLUE) if colour else heading]
    rows_by_catalog: dict[str, list[str]] = {}
    for plan in plans:
        if plan.catalog is None:
            lines += _rows(plan=plan, indent="  ", colour=colour)
            continue
        if plan.catalog not in rows_by_catalog:
            rows_by_catalog[plan.catalog] = []
        rows_by_catalog[plan.catalog] += _rows(plan=plan, indent="    ", colour=colour)
    for catalog, rows in rows_by_catalog.items():
        if not rows:
            continue
        heading = f"  Catalog {catalog}"
        if colour:
            heading = coloured(text=heading, colour=Colour.LIGHT_BLUE)
        lines += ["", heading, *rows]
    if len(lines) == 1:
        lines.append("  Nothing to do.")
    return "\n".join(lines)


def _rows(plan: Plan, indent: str, colour: bool) -> list[str]:
    rows: list[str] = []
    orphaned_by_name = {str(each.name): each for each in plan.orphaned_roles}
    for change in plan.changes:
        if isinstance(change, LockOutRole) and change.name in orphaned_by_name:
            rows += _orphaned_rows(
                heading=change.description,
                orphaned=orphaned_by_name.pop(change.name),
                indent=indent,
                colour=colour,
            )
            continue
        kind = change_kind(change=change)
        row = f"{indent}{kind} {change.description}"
        rows.append(coloured(text=row, colour=_CHANGE_COLOUR[kind]) if colour else row)
    # The orphaned roles that are not locked by this plan.
    for orphaned in orphaned_by_name.values():
        rows += _orphaned_rows(
            heading=f"orphaned role {orphaned.name}",
            orphaned=orphaned,
            indent=indent,
            colour=colour,
        )
    for warning in plan.warnings:
        row = f"{indent}Warning: {warning.message}"
        rows.append(coloured(text=row, colour=Colour.YELLOW) if colour else row)
    return rows


def _orphaned_rows(
    heading: str, orphaned: OrphanedRole, indent: str, colour: bool
) -> list[str]:
    rows = [f"{indent}! {heading}"]
    rows += [f"{indent}    {owned}" for owned in orphaned.owned_objects]
    return [coloured(text=row, colour=Colour.PINK) for row in rows] if colour else rows
