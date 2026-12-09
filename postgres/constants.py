from __future__ import annotations
from typing import Final


class PostgresConstants:
    """Values fixed by PostgreSQL itself, not chosen by this library."""

    # NAMEDATALEN - 1: PostgreSQL silently truncates longer identifiers.
    MAX_IDENTIFIER_BYTES: Final = 63
    # How CONNECTION LIMIT writes "no limit", in rolconnlimit and datconnlimit.
    UNLIMITED_CONNECTIONS: Final = -1
    # How a SCRAM-SHA-256 hash starts in rolpassword, and in PASSWORD '...'.
    SCRAM_PREFIX: Final = "SCRAM-SHA-256$"
    # The grantee keyword for every role; it cannot be used as a role name.
    PUBLIC: Final = "public"
    # Role names that start with this are reserved for PostgreSQL's own roles.
    RESERVED_ROLE_PREFIX: Final = "pg_"
