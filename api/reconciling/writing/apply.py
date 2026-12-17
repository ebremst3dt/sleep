from __future__ import annotations
from collections.abc import Sequence
import logging
import re
import psycopg
from api.reconciling.writing.change import Change

logger = logging.getLogger(__name__)


def apply_changes(
    changes: Sequence[Change],
    connection: psycopg.Connection,
) -> None:
    """
    Runs every change in the connection's transaction.
    Either all of them take effect or none do.

    Committing or rolling back also ends whatever else was pending on the connection.

    An error from a statement is raised as it is, with a note that says which
    change it came from: see failure_message.
    """
    if connection.autocommit:
        raise ValueError(
            "the connection is in autocommit mode, so the changes cannot be one transaction"
        )
    try:
        for number, change in enumerate(changes, start=1):
            logger.info("change %d of %d: %s", number, len(changes), change.description)
            try:
                for statement in change.statements:
                    logger.debug(
                        "running: %s",
                        _without_password(statement=statement.as_string(connection)),
                    )
                    connection.execute(statement)
            except psycopg.Error as error:
                error.add_note(
                    f"in change {number} of {len(changes)}: {change.description}"
                )
                raise
        connection.commit()
        logger.info("committed %d change(s)", len(changes))
    except Exception:
        logger.exception("applying the changes failed, so nothing was changed")
        raise
    finally:
        connection.rollback()


def _without_password(statement: str) -> str:
    """For the log, which must not have a password hash in it."""
    return re.sub(r"(PASSWORD\s+)E?'(?:[^']|'')*'", r"\1'***'", statement)


def failure_message(error: Exception) -> str:
    """What went wrong, with the change it came from when apply_changes noted one."""
    notes: list[str] = getattr(error, "__notes__", [])
    return " ".join([str(error).strip(), *notes])
