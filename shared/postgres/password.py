from __future__ import annotations
import psycopg
from shared.postgres.role import RoleName


def hash_password(password: str, role: RoleName, connection: psycopg.Connection) -> str:
    """SCRAM-SHA-256 hash, in the form PostgreSQL stores and accepts as a password.

    The connection is only used to do the hashing client-side; nothing is executed
    on it.
    """
    encoding = connection.info.encoding
    return connection.pgconn.encrypt_password(
        password.encode(encoding), role.encode(encoding), b"scram-sha-256"
    ).decode(encoding)
