from __future__ import annotations
from types import ModuleType
from reconcile.read import postgres_18

# The file of read queries for each supported PostgreSQL major version.
QUERIES_BY_VERSION: dict[int, ModuleType] = {
    18: postgres_18,
}
