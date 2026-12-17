from __future__ import annotations
import logging
from types import ModuleType
from datetime import UTC, datetime, timedelta
from typing import Any, LiteralString
from collections.abc import Callable, Iterable
import psycopg
from postgres.catalog import CatalogGrant, CatalogPrivilege
from postgres.constants import PostgresConstants
from postgres.grants import SequenceGrant, SequencePrivilege, TableGrant, TablePrivilege
from postgres.role import Role, RoleName, require_role_name
from postgres.schema import SchemaGrant, SchemaPrivilege
from reconciling.state import (
    CatalogState,
    ClusterState,
    DefaultPrivilegesKey,
    RelationName,
)
from reconciling.reading.postgres_versions import QUERIES_BY_VERSION
from role_names import RoleNames

logger = logging.getLogger(__name__)


def _fetch(
    connection: psycopg.Connection,
    name: str,
    query: LiteralString,
    parameters: dict[str, str] | None,
) -> list[tuple[Any, ...]]:
    rows = connection.execute(query, parameters).fetchall()
    logger.debug("query %s returned %d row(s)", name, len(rows), stacklevel=2)
    return rows


def _follows_naming_rule(name: RoleName) -> bool:
    try:
        require_role_name(name=name)
    except ValueError:
        return False
    return True


def _datetime(seconds_since_1970: float) -> datetime:
    """PostgreSQL holds years far past what a datetime can: those become the last
    datetime there is."""
    try:
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds_since_1970)
    except OverflowError:
        return datetime.max.replace(tzinfo=UTC)


def _held_by_environment(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """The rows of a privilege query whose grantee, the column before the last, is
    PUBLIC or a role that read_cluster_state reads, with that grantee as a
    RoleName. A role that is left alone keeps what it holds."""
    kept: list[tuple[Any, ...]] = []
    for row in rows:
        *before, grantee, privilege = row
        if grantee is None:
            kept.append(row)
        elif _follows_naming_rule(name=RoleName(grantee)):
            kept.append((*before, RoleName(grantee), privilege))
    return kept


def _grants[Target, PrivilegeType, Grant](
    held: Iterable[tuple[Target, RoleName | None, PrivilegeType]],
    grant_class: Callable[[frozenset[PrivilegeType], RoleName | None, bool], Grant],
) -> dict[Target, tuple[Grant, ...]]:
    """One grant per target and grantee, with every privilege that grantee holds on
    the target. held is one (target, grantee, privilege) per privilege, where a
    grantee of None is PUBLIC."""
    privileges: dict[Target, dict[RoleName | None, set[PrivilegeType]]] = {}
    for target, grantee, privilege in held:
        if target not in privileges:
            privileges[target] = {}
        if grantee not in privileges[target]:
            privileges[target][grantee] = set()
        privileges[target][grantee].add(privilege)
    grants: dict[Target, tuple[Grant, ...]] = {}
    for target, by_grantee in privileges.items():
        grants[target] = tuple(
            grant_class(frozenset(by_grantee[grantee]), grantee, grantee is None)
            for grantee in sorted(by_grantee, key=_public_first)
        )
    return grants


def _public_first(grantee: RoleName | None) -> str:
    return "" if grantee is None else grantee


def _queries_for(names: RoleNames, connection: psycopg.Connection) -> ModuleType:
    """Raises RuntimeError when the cluster is not the PostgreSQL version the config
    targets."""
    targeted_version = names.config.postgres_version
    major_version = connection.info.server_version // 10000
    if major_version != targeted_version:
        raise RuntimeError(
            f"the cluster is PostgreSQL {major_version}, "
            f"but the config targets PostgreSQL {targeted_version}"
        )
    return QUERIES_BY_VERSION[targeted_version]


def _connected_catalog(queries: ModuleType, connection: psycopg.Connection) -> str:
    catalog_row = connection.execute(queries.CATALOG).fetchone()
    return "" if catalog_row is None else catalog_row[0]


def read_cluster_state(
    names: RoleNames, connection: psycopg.Connection
) -> ClusterState:
    """Reads the roles with those names. Only reads: on a connection that is not in
    autocommit mode this starts a transaction, like any other query.

    Raises RuntimeError before reading anything when the cluster is not the
    PostgreSQL version the config targets.
    """
    queries = _queries_for(names=names, connection=connection)
    prefix = names.prefix
    environment = {"prefix": prefix}
    parents_by_member: dict[str, list[RoleName]] = {}
    for member, parent in sorted(
        _fetch(
            connection=connection,
            name="MEMBERSHIPS",
            query=queries.MEMBERSHIPS,
            parameters=environment,
        )
    ):
        if member not in parents_by_member:
            parents_by_member[member] = []
        parents_by_member[member].append(RoleName(parent))
    roles: dict[RoleName, Role] = {}
    catalogs_used: dict[RoleName, frozenset[str]] = {}
    left_alone: set[str] = set()
    for (
        read_name,
        superuser,
        inherit,
        create_role,
        create_catalog,
        login,
        replication,
        bypass_rls,
        connection_limit,
        valid_until,
        comment,
        settings,
        used_catalogs,
    ) in _fetch(
        connection=connection, name="ROLES", query=queries.ROLES, parameters=environment
    ):
        name = RoleName(read_name)
        if not _follows_naming_rule(name=name):
            logger.warning(
                "role %s starts with %s, but this library would not make a role "
                "with that name: it is left alone, with everything it holds",
                read_name,
                prefix,
            )
            left_alone.add(read_name)
            continue
        unlimited = connection_limit == PostgresConstants.UNLIMITED_CONNECTIONS
        roles[name] = Role(
            name=name,
            superuser=superuser,
            inherit=inherit,
            create_role=create_role,
            create_catalog=create_catalog,
            login=login,
            replication=replication,
            bypass_rls=bypass_rls,
            unlimited_connections=unlimited,
            connection_limit=None if unlimited else connection_limit,
            valid_until=None
            if valid_until is None
            else _datetime(seconds_since_1970=valid_until),
            # Each entry is name=value, and only the value can hold more "=".
            config=dict(setting.split("=", 1) for setting in settings or ()),
            member_of=tuple(parents_by_member.get(name, ())),
            comment=comment,
        )
        catalogs_used[name] = frozenset(used_catalogs)
    owned_objects: dict[RoleName, list[str]] = {}
    owned_in_catalog: dict[RoleName, list[str]] = {}
    for owner, owned, is_in_catalog in sorted(
        _fetch(
            connection=connection,
            name="OWNED_OBJECTS",
            query=queries.OWNED_OBJECTS,
            parameters=environment,
        )
    ):
        if owner not in roles:
            continue
        if owner not in owned_objects:
            owned_objects[owner] = []
        owned_objects[owner].append(owned)
        if not is_in_catalog:
            continue
        if owner not in owned_in_catalog:
            owned_in_catalog[owner] = []
        owned_in_catalog[owner].append(owned)
    cluster_state = ClusterState(
        prefix=prefix,
        host=connection.info.host,
        port=connection.info.port,
        roles=roles,
        owned_objects={owner: tuple(owned) for owner, owned in owned_objects.items()},
        owned_in_catalog={
            owner: tuple(owned) for owner, owned in owned_in_catalog.items()
        },
        catalogs_used=catalogs_used,
        other_roles=frozenset(
            name
            for (name,) in _fetch(
                connection=connection,
                name="OTHER_ROLES",
                query=queries.OTHER_ROLES,
                parameters=environment,
            )
        )
        | left_alone,
        catalog=_connected_catalog(queries=queries, connection=connection),
    )
    logger.info(
        "read %d role(s) that start with %s",
        len(cluster_state.roles),
        prefix,
    )
    return cluster_state


def read_catalog_state(
    names: RoleNames, connection: psycopg.Connection
) -> CatalogState:
    """Reads the connected catalog, and the privileges in it of the roles with those
    names. Only reads, and raises, as read_cluster_state does."""
    queries = _queries_for(names=names, connection=connection)
    prefix = names.prefix
    environment = {"prefix": prefix}
    catalog = _connected_catalog(queries=queries, connection=connection)
    catalog_privileges = _held_by_environment(
        rows=_fetch(
            connection=connection,
            name="CATALOG_PRIVILEGES",
            query=queries.CATALOG_PRIVILEGES,
            parameters=environment,
        ),
    )
    schema_privileges = _held_by_environment(
        rows=_fetch(
            connection=connection,
            name="SCHEMA_PRIVILEGES",
            query=queries.SCHEMA_PRIVILEGES,
            parameters=environment,
        ),
    )
    relations = _fetch(
        connection=connection,
        name="RELATIONS",
        query=queries.RELATIONS,
        parameters=None,
    )
    relation_privileges = _held_by_environment(
        rows=_fetch(
            connection=connection,
            name="RELATION_PRIVILEGES",
            query=queries.RELATION_PRIVILEGES,
            parameters=environment,
        ),
    )
    default_privileges = _held_by_environment(
        rows=_fetch(
            connection=connection,
            name="DEFAULT_PRIVILEGES",
            query=queries.DEFAULT_PRIVILEGES,
            parameters=environment,
        ),
    )
    catalog_state = CatalogState(
        prefix=prefix,
        host=connection.info.host,
        port=connection.info.port,
        catalog=catalog,
        catalog_grants=_grants(
            held=(
                (catalog, grantee, CatalogPrivilege(value=privilege))
                for grantee, privilege in catalog_privileges
            ),
            grant_class=CatalogGrant,
        ).get(catalog, ()),
        schemas=frozenset(
            schema
            for (schema,) in _fetch(
                connection=connection,
                name="SCHEMAS",
                query=queries.SCHEMAS,
                parameters=None,
            )
        ),
        schema_grants=_grants(
            held=(
                (schema, grantee, SchemaPrivilege(value=privilege))
                for schema, grantee, privilege in schema_privileges
            ),
            grant_class=SchemaGrant,
        ),
        tables=frozenset(
            RelationName(schema=schema, name=name)
            for schema, name, is_sequence in relations
            if not is_sequence
        ),
        sequences=frozenset(
            RelationName(schema=schema, name=name)
            for schema, name, is_sequence in relations
            if is_sequence
        ),
        table_grants=_grants(
            held=(
                (
                    RelationName(schema=schema, name=name),
                    grantee,
                    TablePrivilege(value=privilege),
                )
                for schema, name, is_sequence, grantee, privilege in relation_privileges
                if not is_sequence
            ),
            grant_class=TableGrant,
        ),
        sequence_grants=_grants(
            held=(
                (
                    RelationName(schema=schema, name=name),
                    grantee,
                    SequencePrivilege(value=privilege),
                )
                for schema, name, is_sequence, grantee, privilege in relation_privileges
                if is_sequence
            ),
            grant_class=SequenceGrant,
        ),
        default_table_grants=_grants(
            held=(
                (
                    DefaultPrivilegesKey(schema=schema, creator=RoleName(creator)),
                    grantee,
                    TablePrivilege(value=privilege),
                )
                for creator, schema, for_sequences, grantee, privilege in default_privileges
                if not for_sequences
            ),
            grant_class=TableGrant,
        ),
        default_sequence_grants=_grants(
            held=(
                (
                    DefaultPrivilegesKey(schema=schema, creator=RoleName(creator)),
                    grantee,
                    SequencePrivilege(value=privilege),
                )
                for creator, schema, for_sequences, grantee, privilege in default_privileges
                if for_sequences
            ),
            grant_class=SequenceGrant,
        ),
    )
    logger.info("read %d schema(s) in catalog %s", len(catalog_state.schemas), catalog)
    return catalog_state
