from __future__ import annotations
import logging
import psycopg
from reconcile.plan import Plan

logger = logging.getLogger(__name__)


def apply_plan(plan: Plan, connection: psycopg.Connection, commit: bool = True) -> None:
    """Runs every step in the connection's transaction, so either all of them take
    effect or none do.

    With commit=False the steps are run and then rolled back, which proves that they
    work in this cluster without changing it. Committing or rolling back also ends
    whatever else was pending on the connection.
    """
    if connection.autocommit:
        raise ValueError(
            "apply_plan needs a connection that is not in autocommit mode, or each "
            "statement would take effect on its own"
        )
    try:
        for number, step in enumerate(plan.steps, start=1):
            logger.info("step %d of %d: %s", number, len(plan.steps), step.description)
            for statement in step.statements:
                logger.debug("running: %s", statement.as_string(connection))
                connection.execute(statement)
        if commit:
            connection.commit()
            logger.info("committed %d steps", len(plan.steps))
    except Exception:
        logger.exception("applying the plan failed, so nothing was changed")
        raise
    finally:
        # Undoes everything after a failure or with commit=False, and does nothing
        # after a commit.
        connection.rollback()
    if not commit:
        logger.info("ran %d steps and rolled them back", len(plan.steps))
