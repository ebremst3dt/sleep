"""What is declared for a cluster, and how each part of it is saved and loaded. Use
store.store.Store, which does it for a whole cluster."""

from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass
from typing import NewType
from psycopg.types.json import Jsonb
from postgres.catalog import Catalog, CatalogGrant, CatalogPrivilege
from postgres.grants import SequenceGrant, SequencePrivilege, TableGrant, TablePrivilege
from postgres.role import Role, RoleName
from postgres.schema import Schema, SchemaGrant, SchemaPrivilege
from reconciling.change import TargetKind
from schema_roles import without_end
from store.tables import StoreTables

# No PostgreSQL equivalent: a declared grant of any of the four kinds, each stored as
# one row of the table privilege_grant.
type DeclaredGrant = CatalogGrant | SchemaGrant | TableGrant | SequenceGrant


@dataclass(frozen=True)
class ClusterSettings:
    """No PostgreSQL equivalent: where a cluster is reached, and how the app treats it.
    What should be in it is a postgres.cluster.ClusterDeclaration."""

    name: str  # the app's own name for the cluster
    host: str  # the host, or the directory of its socket
    port: int  # the port it listens on
    # No PostgreSQL equivalent: whether a pulse applies the plan it makes for the
    # cluster, or only records it.
    apply_changes: bool
    # No PostgreSQL equivalent: how many minutes pass between two pulses of the
    # cluster. None = the timer is off for it.
    pulse_minutes: int | None


# No PostgreSQL equivalent: what the platform is called, such as "rolekeeper". Any text
# that is not empty, from RK_PLATFORM_NAME. Not the short name that the role names start
# with: that is platform_short_name in config.Config.
PlatformName = NewType("PlatformName", str)


@dataclass(frozen=True)
class Platform:
    """No PostgreSQL equivalent: the clusters that one running app manages."""

    name: PlatformName  # the config's platform_name
    clusters: list[ClusterSettings]  # the clusters in the store that are part of it


def require_end_dates(roles: Collection[Role]) -> None:
    for role in roles:
        for parent in without_end(role=role):
            raise ValueError(
                f"role {role.name!r} needs an end date for being a member of {parent!r}"
            )


def save_role_row(tables: StoreTables, cluster: str, role: Role) -> None:
    """Without the roles it is a member of: see save_memberships. A role that is
    already stored is replaced, but keeps its password when the given one has none."""
    settings: dict[str, str | list[str]] = {}
    for setting, value in role.config.items():
        settings[setting] = value if isinstance(value, str) else list(value)
    tables.execute(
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
        parameters=(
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


def save_memberships(tables: StoreTables, cluster: str, role: Role) -> None:
    """Every role in its member_of must be stored already."""
    for parent in role.member_of:
        tables.execute(
            query="INSERT INTO {schema}.membership "
            "(cluster, member, parent, valid_until) VALUES (%s, %s, %s, %s)",
            parameters=(cluster, role.name, parent, role.member_until.get(parent)),
        )


def save_schema(
    tables: StoreTables,
    cluster: str,
    catalog: str,
    schema: Schema,
) -> None:
    tables.execute(
        query="INSERT INTO {schema}.schema (cluster, catalog, name, owner, comment) "
        "VALUES (%s, %s, %s, %s, %s)",
        parameters=(cluster, catalog, schema.name, schema.owner, schema.comment),
    )
    for creator in schema.table_creators:
        tables.execute(
            query="INSERT INTO {schema}.table_creator (cluster, catalog, schema, role) "
            "VALUES (%s, %s, %s, %s)",
            parameters=(cluster, catalog, schema.name, creator),
        )
    for grant in schema.grants:
        save_grant(
            tables=tables,
            cluster=cluster,
            catalog=catalog,
            schema=schema.name,
            target=TargetKind.SCHEMA,
            grant=grant,
        )
    for grant in schema.table_grants:
        save_grant(
            tables=tables,
            cluster=cluster,
            catalog=catalog,
            schema=schema.name,
            target=TargetKind.TABLES,
            grant=grant,
        )
    for grant in schema.sequence_grants:
        save_grant(
            tables=tables,
            cluster=cluster,
            catalog=catalog,
            schema=schema.name,
            target=TargetKind.SEQUENCES,
            grant=grant,
        )


def save_grant(
    tables: StoreTables,
    cluster: str,
    catalog: str,
    schema: str | None,
    target: TargetKind,
    grant: DeclaredGrant,
) -> None:
    with_grant_option = isinstance(grant, SchemaGrant) and grant.with_grant_option
    tables.execute(
        query="""
        INSERT INTO {schema}.privilege_grant (
            cluster, catalog, schema, target, grantee, privileges, with_grant_option
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        parameters=(
            cluster,
            catalog,
            schema,
            target,
            grant.grantee,
            sorted(grant.privileges),
            with_grant_option,
        ),
    )


def load_roles(tables: StoreTables, cluster: str) -> tuple[Role, ...]:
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
    ) in tables.execute(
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
        parameters=(cluster,),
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


def _role_names(names: list[str]) -> tuple[RoleName, ...]:
    return tuple(RoleName(name) for name in names)


def load_membership_admins(
    tables: StoreTables, cluster: str
) -> dict[RoleName, tuple[RoleName, ...]]:
    """A dict because ClusterDeclaration.membership_admins is one."""
    rows = tables.execute(
        query="SELECT role, array_agg(admin ORDER BY admin) "
        "FROM {schema}.membership_admin WHERE cluster = %s GROUP BY role",
        parameters=(cluster,),
    )
    return {RoleName(role): _role_names(names=admins) for role, admins in rows}


def load_catalogs(tables: StoreTables, cluster: str) -> tuple[Catalog, ...]:
    catalogs: list[Catalog] = []
    for (name,) in tables.execute(
        query="SELECT name FROM {schema}.catalog WHERE cluster = %s ORDER BY name",
        parameters=(cluster,),
    ).fetchall():
        grants = load_grants(
            tables=tables,
            cluster=cluster,
            catalog=name,
            schema=None,
        )
        catalogs.append(
            Catalog(
                name=name,
                grants=tuple(g for g in grants if isinstance(g, CatalogGrant)),
                schemas=load_schemas(
                    tables=tables,
                    cluster=cluster,
                    catalog=name,
                ),
            )
        )
    return tuple(catalogs)


def load_schemas(tables: StoreTables, cluster: str, catalog: str) -> tuple[Schema, ...]:
    schemas: list[Schema] = []
    for name, owner, comment, table_creators in tables.execute(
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
        parameters=(cluster, catalog),
    ).fetchall():
        grants = load_grants(
            tables=tables,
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


def load_grants(
    tables: StoreTables,
    cluster: str,
    catalog: str,
    schema: str | None,
) -> list[DeclaredGrant]:
    """The grants on one schema and on its tables and sequences, in the order they
    were stored. With no schema, the grants on the catalog itself."""
    rows = tables.execute(
        query="""
            SELECT target, grantee, privileges, with_grant_option
            FROM {schema}.privilege_grant
            WHERE cluster = %s AND catalog = %s AND schema IS NOT DISTINCT FROM %s
            ORDER BY id
            """,
        parameters=(cluster, catalog, schema),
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
