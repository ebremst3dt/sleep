from __future__ import annotations
from dataclasses import fields
from typing import Any

_KEY = "postgres_column"


def column(name: str) -> dict[str, str]:
    """Field metadata naming the PostgreSQL system column the field maps to."""
    return {_KEY: name}


def postgres_columns(cls: type[Any]) -> dict[str, str]:
    """Maps each field name of a dataclass to its PostgreSQL system column.

    Fields with no matching column are left out.
    """
    return {f.name: f.metadata[_KEY] for f in fields(cls) if _KEY in f.metadata}
