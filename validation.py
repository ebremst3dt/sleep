from __future__ import annotations
from collections import Counter
from collections.abc import Iterable
from typing import Annotated
from postgres.constants import PostgresConstants

# The n in CONNECTION LIMIT n. Python cannot express "greater than zero" in a type, so
# this alias states the intent and postgres_connection_limit enforces it when the
# object is built.
PositiveInt = Annotated[int, "greater than zero"]


def require_unique_names(kind: str, names: Iterable[str]) -> None:
    duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
    if duplicates:
        raise ValueError(f"duplicate {kind} names: {', '.join(duplicates)}")


def postgres_connection_limit(unlimited: bool, limit: PositiveInt | None) -> int:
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
    if limit < 1:
        raise ValueError(f"connection_limit must be a positive integer, got {limit}")
    return limit
