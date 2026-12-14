from __future__ import annotations
import logging
import psycopg
from reconcile.planning.plan import Plan

logger = logging.getLogger(__name__)


def apply_plan(
    plan: Plan, connection: psycopg.Connection, dry_run: bool = False
) -> None:
    """
    Runs every change in the connection's transaction.
    Either all of them take effect or none do.

    With dry_run the changes are run and then rolled back, which proves that they
    work in this cluster without changing it. Committing or rolling back also ends
    whatever else was pending on the connection.
    """
    if connection.autocommit:
        raise ValueError("apply_plan function needs to do the commit itself")
    try:
        changes = plan.changes
        for number, change in enumerate(changes, start=1):
            logger.info("change %d of %d: %s", number, len(changes), change.description)
            for statement in change.statements:
                logger.debug("running: %s", statement.as_string(connection))
                connection.execute(statement)
        if not dry_run:
            connection.commit()
            logger.info("committed %d change(s)", len(plan.changes))
    except Exception:
        logger.exception("applying the plan failed, so nothing was changed")
        raise
    finally:
        connection.rollback()
    if dry_run:
        logger.info("dry run: ran %d change(s) and rolled them back", len(plan.changes))
