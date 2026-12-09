from __future__ import annotations
import logging
from typing import Any, LiteralString
import psycopg
from config import Config
from postgres.catalog import CatalogPrivilege
from postgres.grants import SequencePrivilege, TablePrivilege
from postgres.schema import SchemaPrivilege
from reconcile.state import ClusterState, ExistingGrant, ExistingRole
from reconcile.read.versions import QUERIES_BY_VERSION
from role_names import RoleNames

logger = logging.getLogger(__name__)


def _fetch(
    connection: psycopg.Connection,
    name: str,
    query: LiteralString,
    parameters: dict[str, str] | None,
) -> list[tuple[Any, ...]]:
    rows = connection.execute(query, parameters).fetchall()
    logger.debug("query %s returned %d rows", name, len(rows), stacklevel=2)
    return rows


def read_cluster_state(config: Config, connection: psycopg.Connection) -> ClusterState:
    """Reads the state of the config's environment. Only reads: on a connection
    that is not in autocommit mode this starts a transaction, like any other query.

    Raises RuntimeError before reading anything when the cluster is not the
    PostgreSQL version the config targets.
    """
    major_version = connection.info.server_version // 10000
    if major_version != config.postgres_version:
        raise RuntimeError(
            f"the cluster is PostgreSQL {major_version}, "
            f"but the config targets PostgreSQL {config.postgres_version}"
        )
    queries = QUERIES_BY_VERSION[config.postgres_version]
    prefix = RoleNames(config).prefix
    environment = {"prefix": prefix}
    logger.debug(
        "reading roles that start with %s from PostgreSQL %d", prefix, major_version
    )
    try:
        with connection.transaction():
            passwords = dict(
                _fetch(connection, "PASSWORDS", queries.PASSWORDS, environment)
            )
        passwords_readable = True
    except psycopg.errors.InsufficientPrivilege:
        passwords = {}
        passwords_readable = False
        logger.debug("this connection cannot read pg_authid, so no passwords were read")

    roles: dict[str, ExistingRole] = {}
    for (
        name,
        superuser,
        inherit,
        create_role,
        create_catalog,
        login,
        replication,
        bypass_rls,
        connection_limit,
        valid_until,
        owns_objects,
        used_in_other_catalogs,
    ) in _fetch(connection, "ROLES", queries.ROLES, environment):
        roles[name] = ExistingRole(
            superuser=superuser,
            inherit=inherit,
            create_role=create_role,
            create_catalog=create_catalog,
            login=login,
            replication=replication,
            bypass_rls=bypass_rls,
            connection_limit=connection_limit,
            valid_until=valid_until,
            password=passwords.get(name),
            owns_objects=owns_objects,
            used_in_other_catalogs=used_in_other_catalogs,
        )
    catalog_row = connection.execute(queries.CATALOG).fetchone()
    relations = _fetch(connection, "RELATIONS", queries.RELATIONS, None)
    relation_privileges = _fetch(
        connection, "RELATION_PRIVILEGES", queries.RELATION_PRIVILEGES, environment
    )
    default_privileges = _fetch(
        connection, "DEFAULT_PRIVILEGES", queries.DEFAULT_PRIVILEGES, environment
    )
    state = ClusterState(
        prefix=prefix,
        roles=roles,
        other_roles=frozenset(
            name
            for (name,) in _fetch(
                connection, "OTHER_ROLES", queries.OTHER_ROLES, environment
            )
        ),
        passwords_readable=passwords_readable,
        memberships=frozenset(
            _fetch(connection, "MEMBERSHIPS", queries.MEMBERSHIPS, environment)
        ),
        catalog="" if catalog_row is None else catalog_row[0],
        catalog_privileges=frozenset(
            ExistingGrant(grantee, CatalogPrivilege(privilege))
            for grantee, privilege in _fetch(
                connection,
                "CATALOG_PRIVILEGES",
                queries.CATALOG_PRIVILEGES,
                environment,
            )
        ),
        schemas=frozenset(
            schema for (schema,) in _fetch(connection, "SCHEMAS", queries.SCHEMAS, None)
        ),
        schema_privileges=frozenset(
            ExistingGrant(grantee, SchemaPrivilege(privilege), schema_name=schema)
            for schema, grantee, privilege in _fetch(
                connection, "SCHEMA_PRIVILEGES", queries.SCHEMA_PRIVILEGES, environment
            )
        ),
        tables=frozenset(
            (schema, name) for schema, name, is_sequence in relations if not is_sequence
        ),
        sequences=frozenset(
            (schema, name) for schema, name, is_sequence in relations if is_sequence
        ),
        table_privileges=frozenset(
            ExistingGrant(
                grantee,
                TablePrivilege(privilege),
                schema_name=schema,
                relation_name=name,
            )
            for schema, name, is_sequence, grantee, privilege in relation_privileges
            if not is_sequence
        ),
        sequence_privileges=frozenset(
            ExistingGrant(
                grantee,
                SequencePrivilege(privilege),
                schema_name=schema,
                relation_name=name,
            )
            for schema, name, is_sequence, grantee, privilege in relation_privileges
            if is_sequence
        ),
        default_table_privileges=frozenset(
            ExistingGrant(
                grantee, TablePrivilege(privilege), schema_name=schema, creator=creator
            )
            for creator, schema, for_sequences, grantee, privilege in default_privileges
            if not for_sequences
        ),
        default_sequence_privileges=frozenset(
            ExistingGrant(
                grantee,
                SequencePrivilege(privilege),
                schema_name=schema,
                creator=creator,
            )
            for creator, schema, for_sequences, grantee, privilege in default_privileges
            if for_sequences
        ),
    )
    logger.info(
        "read %d roles that start with %s in catalog %s",
        len(state.roles),
        prefix,
        state.catalog,
    )
    return state
