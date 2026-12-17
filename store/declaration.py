from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass
from typing import LiteralString, NewType
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from config import Config
from postgres.catalog import Catalog, CatalogGrant, CatalogPrivilege
from postgres.cluster import Cluster
from postgres.grants import SequenceGrant, SequencePrivilege, TableGrant, TablePrivilege
from postgres.role import Role, RoleName
from postgres.schema import Schema, SchemaGrant, SchemaPrivilege
from reconciling.change import TargetKind
from schema_roles import without_end
from store.tables import CREATE_TABLES
from validation import require_pulse_minutes, require_unique_names

# No PostgreSQL equivalent: a declared grant of any of the four kinds, each stored as
# one row of the table privilege_grant.
type DeclaredGrant = CatalogGrant | SchemaGrant | TableGrant | SequenceGrant


def in_schema(config: Config, query: LiteralString) -> sql.Composed:
    """The query with {schema} replaced by the schema of the store's tables."""
    return sql.SQL(query).format(schema=sql.Identifier(config.store_schema))


def create_tables(store_connection: psycopg.Connection, config: Config) -> None:
    """Creates the schema config.store_schema and its tables where they do not exist
    yet. Run it on a connection to a catalog that the app does not manage."""
    store_connection.execute(in_schema(config=config, query=CREATE_TABLES))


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
            config=config,
            query="SELECT name, host, port, apply_changes, pulse_minutes "
            "FROM {schema}.cluster WHERE platform = %s ORDER BY name",
        ),
        (config.platform_name,),
    )
    return [
        StoredCluster(
            name=name,
            host=host,
            port=port,
            apply_changes=apply_changes,
            pulse_minutes=pulse_minutes,
        )
        for name, host, port, apply_changes, pulse_minutes in rows
    ]


# No PostgreSQL equivalent: what the platform is called, such as "rolekeeper". Any text
# that is not empty, from RK_PLATFORM_NAME. Not the short name that the role names start
# with: that is platform_short_name in config.Config.
PlatformName = NewType("PlatformName", str)


@dataclass(frozen=True)
class Platform:
    """No PostgreSQL equivalent: the clusters that one running app manages."""

    name: PlatformName  # the config's platform_name
    clusters: list[StoredCluster]  # the clusters in the store that are part of it


def stored_platform(store_connection: psycopg.Connection, config: Config) -> Platform:
    name = PlatformName(config.platform_name)
    return Platform(
        name=name,
        clusters=stored_clusters(store_connection=store_connection, config=config),
    )


def stored_catalogs(
    store_connection: psycopg.Connection, config: Config, cluster: str
) -> list[str]:
    """The names of the catalogs that are declared for the cluster."""
    rows = store_connection.execute(
        in_schema(
            config=config,
            query="SELECT name FROM {schema}.catalog WHERE cluster = %s ORDER BY name",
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
            config=config,
            query="UPDATE {schema}.cluster SET apply_changes = %s "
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
        require_pulse_minutes(minutes=minutes)
    updated = store_connection.execute(
        in_schema(
            config=config,
            query="UPDATE {schema}.cluster SET pulse_minutes = %s "
            "WHERE name = %s AND platform = %s",
        ),
        (minutes, cluster, config.platform_name),
    )
    return updated.rowcount == 1


def save_cluster(store_connection: psycopg.Connection, cluster: Cluster) -> None:
    """Replaces everything stored for the cluster of that name with what is declared,
    and with where the cluster's connection reaches it. A cluster that is new becomes
    part of the config's platform. Does not commit.

    Of a catalog only the name, the grants and the schemas are stored, and the
    order of roles, memberships and table creators is not: load_existing_cluster returns
    them by name.
    """
    _require_end_dates(roles=cluster.roles)
    name, config = cluster.name, cluster.config
    # The cluster's row stays, with its pulses, its timer and whether its changes
    # are applied. A new cluster gets the config's pulse_minutes.
    saved = store_connection.execute(
        in_schema(
            config=config,
            query="""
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
        in_schema(
            config=config, query="DELETE FROM {schema}.catalog WHERE cluster = %s"
        ),
        (name,),
    )
    store_connection.execute(
        in_schema(config=config, query="DELETE FROM {schema}.role WHERE cluster = %s"),
        (name,),
    )
    for role in cluster.roles:
        save_role_row(
            store_connection=store_connection, config=config, cluster=name, role=role
        )
    # After every role: a membership points at two of them.
    for role in cluster.roles:
        save_memberships(
            store_connection=store_connection, config=config, cluster=name, role=role
        )
    for role_name, admins in cluster.membership_admins.items():
        for admin in admins:
            store_connection.execute(
                in_schema(
                    config=config,
                    query="INSERT INTO {schema}.membership_admin (cluster, role, admin) "
                    "VALUES (%s, %s, %s)",
                ),
                (name, role_name, admin),
            )
    for catalog in cluster.catalogs:
        store_connection.execute(
            in_schema(
                config=config,
                query="INSERT INTO {schema}.catalog (cluster, name) VALUES (%s, %s)",
            ),
            (name, catalog.name),
        )
        for grant in catalog.grants:
            _save_grant(
                store_connection=store_connection,
                config=config,
                cluster=name,
                catalog=catalog.name,
                schema=None,
                target=TargetKind.CATALOG,
                grant=grant,
            )
        for schema in catalog.schemas:
            _save_schema(
                store_connection=store_connection,
                config=config,
                cluster=name,
                catalog=catalog.name,
                schema=schema,
            )


def save_role_row(
    store_connection: psycopg.Connection, config: Config, cluster: str, role: Role
) -> None:
    """Without the roles it is a member of: see save_memberships. A role that is
    already stored is replaced, but keeps its password when the given one has none."""
    settings: dict[str, str | list[str]] = {}
    for setting, value in role.config.items():
        settings[setting] = value if isinstance(value, str) else list(value)
    store_connection.execute(
        in_schema(
            config=config,
            query="""
            INSERT INTO {schema}.role AS role (
                cluster, name, superuser, inherit, create_role, create_catalog,
                login, replication, bypass_rls, connection_limit, hashed_password,
                valid_until, settings, comment
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (cluster, name) DO UPDATE SET
                superuser = excluded.superuser,
                inherit = excluded.inherit,
                create_role = excluded.create_role,
                create_catalog = excluded.create_catalog,
                login = excluded.login,
                replication = excluded.replication,
                bypass_rls = excluded.bypass_rls,
                connection_limit = excluded.connection_limit,
                hashed_password = coalesce(
                    excluded.hashed_password, role.hashed_password
                ),
                valid_until = excluded.valid_until,
                settings = excluded.settings,
                comment = excluded.comment
            """,
        ),
        (
            cluster,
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


def save_memberships(
    store_connection: psycopg.Connection, config: Config, cluster: str, role: Role
) -> None:
    """Every role in its member_of must be stored already."""
    for parent in role.member_of:
        store_connection.execute(
            in_schema(
                config=config,
                query="INSERT INTO {schema}.membership "
                "(cluster, member, parent, valid_until) VALUES (%s, %s, %s, %s)",
            ),
            (cluster, role.name, parent, role.member_until.get(parent)),
        )


def save_roles(
    store_connection: psycopg.Connection,
    config: Config,
    cluster: str,
    roles: Collection[Role],
) -> None:
    """Creates each declared role or replaces it, with the roles it is a member of.
    Roles that are not given are left alone. A password stays when the given role has
    none. Does not commit.

    Raises LookupError when the platform has no such cluster, and ValueError when the
    declaration would break a rule; the caller must then roll back.
    """
    _require_end_dates(roles=roles)
    _lock_cluster(store_connection=store_connection, config=config, cluster=cluster)
    require_unique_names(kind="role", names=(role.name for role in roles))
    for role in roles:
        require_unique_names(kind="parent role", names=role.member_of)
        save_role_row(
            store_connection=store_connection, config=config, cluster=cluster, role=role
        )
    # After every role: a membership can point at another one that is given.
    declared = {
        each.name
        for each in load_roles(
            store_connection=store_connection, config=config, cluster=cluster
        )
    }
    for role in roles:
        undeclared = sorted(set(role.member_of) - declared)
        if undeclared:
            raise ValueError(
                f"role {role.name!r} cannot be a member of roles that are not "
                f"declared: {', '.join(undeclared)}"
            )
        store_connection.execute(
            in_schema(
                config=config,
                query="DELETE FROM {schema}.membership WHERE cluster = %s AND member = %s",
            ),
            (cluster, role.name),
        )
        save_memberships(
            store_connection=store_connection, config=config, cluster=cluster, role=role
        )
    # Building the cluster checks every rule. It only keeps the connection and never
    # uses it, so the managed cluster does not have to be reachable for an edit.
    load_existing_cluster(
        store_connection=store_connection,
        name=cluster,
        config=config,
        cluster_connection=store_connection,
    )


def _require_end_dates(roles: Collection[Role]) -> None:
    for role in roles:
        for parent in without_end(role=role):
            raise ValueError(
                f"role {role.name!r} needs an end date for being a member of {parent!r}"
            )


def delete_role(
    store_connection: psycopg.Connection, config: Config, cluster: str, name: RoleName
) -> None:
    """Deletes the declared role with its memberships and grants. Does not commit.

    Raises LookupError when there is no such cluster or role, and ValueError when the
    role owns a declared schema, which the store would delete with it.
    """
    _lock_cluster(store_connection=store_connection, config=config, cluster=cluster)
    owned = store_connection.execute(
        in_schema(
            config=config,
            query="SELECT catalog, name FROM {schema}.schema "
            "WHERE cluster = %s AND owner = %s ORDER BY catalog, name",
        ),
        (cluster, name),
    ).fetchall()
    if owned:
        schemas = ", ".join(f"{catalog}.{schema}" for catalog, schema in owned)
        raise ValueError(f"role {name!r} is the declared owner of {schemas}")
    deleted = store_connection.execute(
        in_schema(
            config=config,
            query="DELETE FROM {schema}.role WHERE cluster = %s AND name = %s",
        ),
        (cluster, name),
    )
    if deleted.rowcount == 0:
        raise LookupError(f"cluster {cluster!r} declares no role named {name!r}")


def _lock_cluster(
    store_connection: psycopg.Connection, config: Config, cluster: str
) -> None:
    """Lets one edit of the cluster through at a time: two that are each allowed can
    break a rule together, such as a circular membership."""
    found = store_connection.execute(
        in_schema(
            config=config,
            query="SELECT FROM {schema}.cluster WHERE name = %s AND platform = %s "
            "FOR NO KEY UPDATE",
        ),
        (cluster, config.platform_name),
    ).fetchone()
    if found is None:
        raise LookupError(
            f"platform {config.platform_name!r} has no cluster named {cluster!r}"
        )


def _save_schema(
    store_connection: psycopg.Connection,
    config: Config,
    cluster: str,
    catalog: str,
    schema: Schema,
) -> None:
    store_connection.execute(
        in_schema(
            config=config,
            query="INSERT INTO {schema}.schema (cluster, catalog, name, owner, comment) "
            "VALUES (%s, %s, %s, %s, %s)",
        ),
        (cluster, catalog, schema.name, schema.owner, schema.comment),
    )
    for creator in schema.table_creators:
        store_connection.execute(
            in_schema(
                config=config,
                query="INSERT INTO {schema}.table_creator (cluster, catalog, schema, role) "
                "VALUES (%s, %s, %s, %s)",
            ),
            (cluster, catalog, schema.name, creator),
        )
    for grant in schema.grants:
        _save_grant(
            store_connection=store_connection,
            config=config,
            cluster=cluster,
            catalog=catalog,
            schema=schema.name,
            target=TargetKind.SCHEMA,
            grant=grant,
        )
    for grant in schema.table_grants:
        _save_grant(
            store_connection=store_connection,
            config=config,
            cluster=cluster,
            catalog=catalog,
            schema=schema.name,
            target=TargetKind.TABLES,
            grant=grant,
        )
    for grant in schema.sequence_grants:
        _save_grant(
            store_connection=store_connection,
            config=config,
            cluster=cluster,
            catalog=catalog,
            schema=schema.name,
            target=TargetKind.SEQUENCES,
            grant=grant,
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
            config=config,
            query="""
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
            config=config,
            query="SELECT FROM {schema}.cluster WHERE name = %s AND platform = %s",
        ),
        (name, config.platform_name),
    ).fetchone()
    if stored_cluster is None:
        raise LookupError(
            f"platform {config.platform_name!r} has no cluster named {name!r}"
        )
    return Cluster(
        name=name,
        config=config,
        connection=cluster_connection,
        roles=load_roles(
            store_connection=store_connection, config=config, cluster=name
        ),
        catalogs=_load_catalogs(
            store_connection=store_connection, config=config, cluster=name
        ),
        membership_admins=_load_membership_admins(
            store_connection=store_connection, config=config, cluster=name
        ),
    )


def _role_names(names: list[str]) -> tuple[RoleName, ...]:
    return tuple(RoleName(name) for name in names)


def load_roles(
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
        ends,
    ) in store_connection.execute(
        in_schema(
            config=config,
            query="""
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
                ),
                ARRAY(
                    SELECT valid_until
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
                member_of=_role_names(names=member_of),
                member_until={
                    RoleName(parent): until
                    for parent, until in zip(member_of, ends, strict=True)
                    if until is not None
                },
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
            config=config,
            query="SELECT role, array_agg(admin ORDER BY admin) "
            "FROM {schema}.membership_admin WHERE cluster = %s GROUP BY role",
        ),
        (cluster,),
    )
    return {RoleName(role): _role_names(names=admins) for role, admins in rows}


def _load_catalogs(
    store_connection: psycopg.Connection, config: Config, cluster: str
) -> tuple[Catalog, ...]:
    catalogs: list[Catalog] = []
    for (name,) in store_connection.execute(
        in_schema(
            config=config,
            query="SELECT name FROM {schema}.catalog WHERE cluster = %s ORDER BY name",
        ),
        (cluster,),
    ).fetchall():
        grants = _load_grants(
            store_connection=store_connection,
            config=config,
            cluster=cluster,
            catalog=name,
            schema=None,
        )
        catalogs.append(
            Catalog(
                name=name,
                grants=tuple(g for g in grants if isinstance(g, CatalogGrant)),
                schemas=_load_schemas(
                    store_connection=store_connection,
                    config=config,
                    cluster=cluster,
                    catalog=name,
                ),
            )
        )
    return tuple(catalogs)


def _load_schemas(
    store_connection: psycopg.Connection, config: Config, cluster: str, catalog: str
) -> tuple[Schema, ...]:
    schemas: list[Schema] = []
    for name, owner, comment, table_creators in store_connection.execute(
        in_schema(
            config=config,
            query="""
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
        grants = _load_grants(
            store_connection=store_connection,
            config=config,
            cluster=cluster,
            catalog=catalog,
            schema=name,
        )
        schemas.append(
            Schema(
                name=name,
                owner=None if owner is None else RoleName(owner),
                table_creators=_role_names(names=table_creators),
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
            config=config,
            query="""
            SELECT target, grantee, privileges, with_grant_option
            FROM {schema}.privilege_grant
            WHERE cluster = %s AND catalog = %s AND schema IS NOT DISTINCT FROM %s
            ORDER BY id
            """,
        ),
        (cluster, catalog, schema),
    )
    return [
        _grant(
            target=TargetKind(value=target),
            grantee=grantee,
            privileges=privileges,
            with_grant_option=with_grant_option,
        )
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
            privileges=frozenset(
                CatalogPrivilege(value=privilege) for privilege in privileges
            ),
            grantee=role,
            public=public,
        )
    if target is TargetKind.SCHEMA:
        return SchemaGrant(
            privileges=frozenset(
                SchemaPrivilege(value=privilege) for privilege in privileges
            ),
            grantee=role,
            public=public,
            with_grant_option=with_grant_option,
        )
    if target is TargetKind.TABLES:
        return TableGrant(
            privileges=frozenset(
                TablePrivilege(value=privilege) for privilege in privileges
            ),
            grantee=role,
            public=public,
        )
    return SequenceGrant(
        privileges=frozenset(
            SequencePrivilege(value=privilege) for privilege in privileges
        ),
        grantee=role,
        public=public,
    )
