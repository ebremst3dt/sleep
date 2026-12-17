from __future__ import annotations
from collections import Counter
from collections.abc import Iterable
import re
from typing import Annotated
from psycopg import sql
from shared.postgres.constants import PostgresConstants

# The n in CONNECTION LIMIT n, where 0 allows no connections at all. Python cannot
# express "zero or more" in a type, so this alias states the intent and
# postgres_connection_limit enforces it when the object is built.
NonNegativeInt = Annotated[int, "zero or more"]


def require_unique_names(kind: str, names: Iterable[str]) -> None:
    duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
    if duplicates:
        raise ValueError(f"duplicate {kind} names: {', '.join(duplicates)}")


# The longest platform_short_name and cluster name. PostgreSQL allows a role name of 63
# bytes, and with slp_local_dev_ in front of each the rest has to fit too, such as
# warehouse_finance_write.
LONGEST_PLATFORM = 8
LONGEST_CLUSTER = 16


def require_name_part(kind: str, part: str, longest: int) -> None:
    problem = name_part_problem(kind=kind, part=part, longest=longest)
    if problem is not None:
        raise ValueError(problem)


def name_part_problem(kind: str, part: str, longest: int) -> str | None:
    """Why it cannot be a part of every role name that an underscore follows. None = it
    can. Without underscores of its own, two different sets of parts can never make the
    same start of a name."""
    if not re.fullmatch(r"[a-z][a-z0-9]*", part):
        return (
            f"{kind} {part!r} is part of every role name, so it must start with a "
            "lowercase letter and contain only lowercase letters and digits"
        )
    if len(part) > longest:
        return (
            f"{kind} {part!r} is part of every role name, which PostgreSQL limits, so "
            f"it can be at most {longest} characters"
        )
    return None


def postgres_connection_limit(unlimited: bool, limit: NonNegativeInt | None) -> int:
    """Returns the value PostgreSQL expects, which writes "unlimited" as -1."""
    if unlimited:
        if limit is not None:
            raise ValueError(
                "connection_limit is set, so unlimited_connections must be False"
            )
        return PostgresConstants.UNLIMITED_CONNECTIONS
    if limit is None:
        raise ValueError(
            "unlimited_connections is False, so connection_limit must be set"
        )
    if limit < 0:
        raise ValueError(f"connection_limit must be zero or more, got {limit}")
    return limit


def connection_limit_sql(limit: int) -> sql.Composable:
    """The number after CONNECTION LIMIT. psycopg writes a negative number with a
    space in front of it, which would leave two spaces in the statement; -1 is the
    only negative limit there is."""
    if limit == PostgresConstants.UNLIMITED_CONNECTIONS:
        return sql.SQL("-1")
    return sql.Literal(limit)


def require_reconcile_minutes(minutes: int) -> None:
    """At least 5, so that a cluster is not read all the time, and at most 1440,
    which is once a day."""
    if not 5 <= minutes <= 1440:
        raise ValueError(f"reconcile minutes is {minutes}, but must be from 5 to 1440")
