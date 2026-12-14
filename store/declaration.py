from __future__ import annotations
from dataclasses import dataclass
from typing import LiteralString
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from config import Config
from postgres.catalog import Catalog, CatalogGrant, CatalogPrivilege
from postgres.cluster import Cluster
from postgres.grants import SequenceGrant, SequencePrivilege, TableGrant, TablePrivilege
from postgres.role import Role, RoleName
from postgres.schema import Schema, SchemaGrant, SchemaPrivilege
from reconcile.change import TargetKind
from store.tables import CREATE_TABLES
from validation import require_pulse_minutes

# No PostgreSQL equivalent: a declared grant of any of the four kinds, each stored as
# one row of the table privilege_grant.
type DeclaredGrant = CatalogGrant | SchemaGrant | TableGrant | SequenceGrant


def in_schema(config: Config, query: LiteralString) -> sql.Composed:
    """The query with {schema} replaced by the schema of the store's tables."""
    return sql.SQL(query).format(schema=sql.Identifier(config.store_schema))


def create_tables(store_connection: psycopg.Connection, config: Config) -> None:
    """Creates the schema config.store_schema and its tables where they do not exist
    yet. Run it on a connection to a catalog that the app does not manage."""
    store_connection.execute(in_schema(config, CREATE_TABLES))


@dataclass(frozen=True)
class StoredCluster:
    """No PostgreSQL equivalent: a cluster the store has a declaration for, and where
    it is reached."""

    name: str  # the app's own name for the cluster
    host: str  # the host, or the directory of its socket
    port: int  # the port it listens on
    # No PostgreSQL equivalent: whether a pulse applies the plan it makes for the
    # cluster, or only records it.
    apply_changes: bool
    # No PostgreSQL equivalent: how many minutes pass between two pulses of the
    # cluster. None = the timer is off for it.
    pulse_minutes: int | None


def stored_clusters(
    store_connection: psycopg.Connection, config: Config
) -> list[StoredCluster]:
    """The clusters of the config's platform."""
    rows = store_connection.execute(
        in_schema(
            config,
            "SELECT name, host, port, apply_changes, pulse_minutes "
            "FROM {schema}.cluster WHERE platform = %s ORDER BY name",
        ),
        (config.platform_name,),
    )
    return [
        StoredCluster(name, host, port, apply_changes, pulse_minutes)
        for name, host, port, apply_changes, pulse_minutes in rows
    ]


@dataclass(frozen=True)
class Platform:
    """No PostgreSQL equivalent: the clusters that one running app manages."""

    name: str  # the config's platform_name
    clusters: list[StoredCluster]  # the clusters in the store that are part of it


def stored_platform(store_connection: psycopg.Connection, config: Config) -> Platform:
    return Platform(config.platform_name, stored_clusters(store_connection, config))


def stored_catalogs(
    store_connection: psycopg.Connection, config: Config, cluster: str
) -> list[str]:
    """The names of the catalogs that are declared for the cluster."""
    rows = store_connection.execute(
        in_schema(
            config, "SELECT name FROM {schema}.catalog WHERE cluster = %s ORDER BY name"
        ),
        (cluster,),
    )
    return [name for (name,) in rows]


def set_apply_changes(
    store_connection: psycopg.Connection, config: Config, cluster: str, apply: bool
) -> bool:
    """Whether the platform has a cluster of that name. Does not commit."""
    updated = store_connection.execute(
        in_schema(
            config,
            "UPDATE {schema}.cluster SET apply_changes = %s "
            "WHERE name = %s AND platform = %s",
        ),
        (apply, cluster, config.platform_name),
    )
    return updated.rowcount == 1


def set_pulse_minutes(
    store_connection: psycopg.Connection,
    config: Config,
    cluster: str,
    minutes: int | None,
) -> bool:
    """Whether the platform has a cluster of that name. None turns the timer off for
    it.
    Does not commit."""
    if minutes is not None:
        require_pulse_minutes(minutes)
    updated = store_connection.execute(
        in_schema(
            config,
            "UPDATE {schema}.cluster SET pulse_minutes = %s "
            "WHERE name = %s AND platform = %s",
        ),
        (minutes, cluster, config.platform_name),
    )
    return updated.rowcount == 1


def save_cluster(
    store_connection: psycopg.Connection, name: str, cluster: Cluster
) -> None:
    """Replaces everything stored for the cluster of that name with what is
    declared, and with where the cluster's connection reaches it. A cluster that
    is new becomes part of the config's platform. Does not commit.

    Of a catalog only the name, the grants and the schemas are stored, and the
    order of roles, memberships and table creators is not: load_existing_cluster returns
    them by name.
    """
    config = cluster.config
    # The cluster's row stays, with its pulses, its timer and whether its changes
    # are applied. A new cluster gets the config's pulse_minutes.
    saved = store_connection.execute(
        in_schema(
            config,
            """
            INSERT INTO {schema}.cluster AS cluster (
                name, platform, host, port, pulse_minutes
            )
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (name) DO UPDATE SET host = excluded.host, port = excluded.port
            WHERE cluster.platform = excluded.platform
            """,
        ),
        (
            name,
            config.platform_name,
            cluster.connection.info.host,
            cluster.connection.info.port,
            # 0 in the config = a new cluster starts with the timer off.
            config.pulse_minutes or None,
        ),
    )
    if saved.rowcount == 0:
        raise ValueError(f"cluster {name!r} is part of another platform")
    # Everything else that is declared hangs on a role or a catalog.
    store_connection.execute(
        in_schema(config, "DELETE FROM {schema}.catalog WHERE cluster = %s"), (name,)
    )
    store_connection.execute(
        in_schema(config, "DELETE FROM {schema}.role WHERE cluster = %s"), (name,)
    )
    for role in cluster.roles:
        settings: dict[str, str | list[str]] = {}
        for setting, value in role.config.items():
            settings[setting] = value if isinstance(value, str) else list(value)
        store_connection.execute(
            in_schema(
                config,
                """
            INSERT INTO {schema}.role (
                cluster, name, superuser, inherit, create_role, create_catalog,
                login, replication, bypass_rls, connection_limit, hashed_password,
                valid_until, settings, comment
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            ),
            (
                name,
                role.name,
                role.superuser,
                role.inherit,
                role.create_role,
                role.create_catalog,
                role.login,
                role.replication,
                role.bypass_rls,
                None if role.unlimited_connections else role.connection_limit,
                role.hashed_password,
                role.valid_until,
                Jsonb(settings),
                role.comment,
            ),
        )
    # After every role: a membership points at two of them.
    for role in cluster.roles:
        for parent in role.member_of:
            store_connection.execute(
                in_schema(
                    config,
                    "INSERT INTO {schema}.membership (cluster, member, parent) "
                    "VALUES (%s, %s, %s)",
                ),
                (name, role.name, parent),
            )
    for role_name, admins in cluster.membership_admins.items():
        for admin in admins:
            store_connection.execute(
                in_schema(
                    config,
                    "INSERT INTO {schema}.membership_admin (cluster, role, admin) "
                    "VALUES (%s, %s, %s)",
                ),
                (name, role_name, admin),
            )
    for catalog in cluster.catalogs:
        store_connection.execute(
            in_schema(
                config, "INSERT INTO {schema}.catalog (cluster, name) VALUES (%s, %s)"
            ),
            (name, catalog.name),
        )
        for grant in catalog.grants:
            _save_grant(
                store_connection,
                config,
                name,
                catalog.name,
                None,
                TargetKind.CATALOG,
                grant,
            )
        for schema in catalog.schemas:
            _save_schema(store_connection, config, name, catalog.name, schema)


def _save_schema(
    store_connection: psycopg.Connection,
    config: Config,
    cluster: str,
    catalog: str,
    schema: Schema,
) -> None:
    store_connection.execute(
        in_schema(
            config,
            "INSERT INTO {schema}.schema (cluster, catalog, name, owner, comment) "
            "VALUES (%s, %s, %s, %s, %s)",
        ),
        (cluster, catalog, schema.name, schema.owner, schema.comment),
    )
    for creator in schema.table_creators:
        store_connection.execute(
            in_schema(
                config,
                "INSERT INTO {schema}.table_creator (cluster, catalog, schema, role) "
                "VALUES (%s, %s, %s, %s)",
            ),
            (cluster, catalog, schema.name, creator),
        )
    for grant in schema.grants:
        _save_grant(
            store_connection,
            config,
            cluster,
            catalog,
            schema.name,
            TargetKind.SCHEMA,
            grant,
        )
    for grant in schema.table_grants:
        _save_grant(
            store_connection,
            config,
            cluster,
            catalog,
            schema.name,
            TargetKind.TABLES,
            grant,
        )
    for grant in schema.sequence_grants:
        _save_grant(
            store_connection,
            config,
            cluster,
            catalog,
            schema.name,
            TargetKind.SEQUENCES,
            grant,
        )


def _save_grant(
    store_connection: psycopg.Connection,
    config: Config,
    cluster: str,
    catalog: str,
    schema: str | None,
    target: TargetKind,
    grant: DeclaredGrant,
) -> None:
    with_grant_option = isinstance(grant, SchemaGrant) and grant.with_grant_option
    store_connection.execute(
        in_schema(
            config,
            """
        INSERT INTO {schema}.privilege_grant (
            cluster, catalog, schema, target, grantee, privileges, with_grant_option
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        ),
        (
            cluster,
            catalog,
            schema,
            target,
            grant.grantee,
            sorted(grant.privileges),
            with_grant_option,
        ),
    )


def load_existing_cluster(
    store_connection: psycopg.Connection,
    name: str,
    config: Config,
    cluster_connection: psycopg.Connection,
) -> Cluster:
    """Builds the cluster from what is stored for that name. connection is the one
    to the managed cluster, not to the store_connection.

    Raises what Cluster and its parts raise for a declaration that breaks their
    rules, and LookupError for a name that the config's platform has no cluster
    of.
    """
    stored_cluster = store_connection.execute(
        in_schema(
            config, "SELECT FROM {schema}.cluster WHERE name = %s AND platform = %s"
        ),
        (name, config.platform_name),
    ).fetchone()
    if stored_cluster is None:
        raise LookupError(
            f"platform {config.platform_name!r} has no cluster named {name!r}"
        )
    return Cluster(
        config=config,
        connection=cluster_connection,
        roles=_load_roles(store_connection, config, name),
        catalogs=_load_catalogs(store_connection, config, name),
        membership_admins=_load_membership_admins(store_connection, config, name),
    )


def _role_names(names: list[str]) -> tuple[RoleName, ...]:
    return tuple(RoleName(name) for name in names)


def _load_roles(
    store_connection: psycopg.Connection, config: Config, cluster: str
) -> tuple[Role, ...]:
    roles: list[Role] = []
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
        hashed_password,
        valid_until,
        settings,
        comment,
        member_of,
    ) in store_connection.execute(
        in_schema(
            config,
            """
            SELECT
                name, superuser, inherit, create_role, create_catalog, login,
                replication, bypass_rls, connection_limit, hashed_password,
                valid_until, settings, comment,
                ARRAY(
                    SELECT parent
                    FROM {schema}.membership AS membership
                    WHERE membership.cluster = role.cluster
                        AND membership.member = role.name
                    ORDER BY parent
                )
            FROM {schema}.role AS role
            WHERE cluster = %s
            ORDER BY name
            """,
        ),
        (cluster,),
    ):
        # A dict because Role.config is one.
        role_settings: dict[str, str | tuple[str, ...]] = {}
        for setting, value in settings.items():
            role_settings[setting] = value if isinstance(value, str) else tuple(value)
        roles.append(
            Role(
                name=RoleName(name),
                superuser=superuser,
                inherit=inherit,
                create_role=create_role,
                create_catalog=create_catalog,
                login=login,
                replication=replication,
                bypass_rls=bypass_rls,
                unlimited_connections=connection_limit is None,
                connection_limit=connection_limit,
                hashed_password=hashed_password,
                valid_until=valid_until,
                config=role_settings,
                member_of=_role_names(member_of),
                comment=comment,
            )
        )
    return tuple(roles)


def _load_membership_admins(
    store_connection: psycopg.Connection, config: Config, cluster: str
) -> dict[RoleName, tuple[RoleName, ...]]:
    """A dict because Cluster.membership_admins is one."""
    rows = store_connection.execute(
        in_schema(
            config,
            "SELECT role, array_agg(admin ORDER BY admin) "
            "FROM {schema}.membership_admin WHERE cluster = %s GROUP BY role",
        ),
        (cluster,),
    )
    return {RoleName(role): _role_names(admins) for role, admins in rows}


def _load_catalogs(
    store_connection: psycopg.Connection, config: Config, cluster: str
) -> tuple[Catalog, ...]:
    catalogs: list[Catalog] = []
    for (name,) in store_connection.execute(
        in_schema(
            config, "SELECT name FROM {schema}.catalog WHERE cluster = %s ORDER BY name"
        ),
        (cluster,),
    ).fetchall():
        grants = _load_grants(store_connection, config, cluster, name, None)
        catalogs.append(
            Catalog(
                name=name,
                grants=tuple(g for g in grants if isinstance(g, CatalogGrant)),
                schemas=_load_schemas(store_connection, config, cluster, name),
            )
        )
    return tuple(catalogs)


def _load_schemas(
    store_connection: psycopg.Connection, config: Config, cluster: str, catalog: str
) -> tuple[Schema, ...]:
    schemas: list[Schema] = []
    for name, owner, comment, table_creators in store_connection.execute(
        in_schema(
            config,
            """
            SELECT
                name, owner, comment,
                ARRAY(
                    SELECT role
                    FROM {schema}.table_creator AS creator
                    WHERE creator.cluster = schema.cluster
                        AND creator.catalog = schema.catalog
                        AND creator.schema = schema.name
                    ORDER BY role
                )
            FROM {schema}.schema AS schema
            WHERE cluster = %s AND catalog = %s
            ORDER BY name
            """,
        ),
        (cluster, catalog),
    ).fetchall():
        grants = _load_grants(store_connection, config, cluster, catalog, name)
        schemas.append(
            Schema(
                name=name,
                owner=None if owner is None else RoleName(owner),
                table_creators=_role_names(table_creators),
                grants=tuple(g for g in grants if isinstance(g, SchemaGrant)),
                table_grants=tuple(g for g in grants if isinstance(g, TableGrant)),
                sequence_grants=tuple(
                    g for g in grants if isinstance(g, SequenceGrant)
                ),
                comment=comment,
            )
        )
    return tuple(schemas)


def _load_grants(
    store_connection: psycopg.Connection,
    config: Config,
    cluster: str,
    catalog: str,
    schema: str | None,
) -> list[DeclaredGrant]:
    """The grants on one schema and on its tables and sequences, in the order they
    were stored. With no schema, the grants on the catalog itself."""
    rows = store_connection.execute(
        in_schema(
            config,
            """
            SELECT target, grantee, privileges, with_grant_option
            FROM {schema}.privilege_grant
            WHERE cluster = %s AND catalog = %s AND schema IS NOT DISTINCT FROM %s
            ORDER BY id
            """,
        ),
        (cluster, catalog, schema),
    )
    return [
        _grant(TargetKind(target), grantee, privileges, with_grant_option)
        for target, grantee, privileges, with_grant_option in rows
    ]


def _grant(
    target: TargetKind,
    grantee: str | None,
    privileges: list[str],
    with_grant_option: bool,
) -> DeclaredGrant:
    role = None if grantee is None else RoleName(grantee)
    public = grantee is None
    if target is TargetKind.CATALOG:
        return CatalogGrant(
            frozenset(CatalogPrivilege(privilege) for privilege in privileges),
            role,
            public,
        )
    if target is TargetKind.SCHEMA:
        return SchemaGrant(
            frozenset(SchemaPrivilege(privilege) for privilege in privileges),
            role,
            public,
            with_grant_option,
        )
    if target is TargetKind.TABLES:
        return TableGrant(
            frozenset(TablePrivilege(privilege) for privilege in privileges),
            role,
            public,
        )
    return SequenceGrant(
        frozenset(SequencePrivilege(privilege) for privilege in privileges),
        role,
        public,
    )
