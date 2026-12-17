"""The cluster that the browser tests start with, and how to look in it."""

from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import psycopg
from psycopg import sql
from api.cluster import ClusterDeclaration
from api.config import Config
from shared.postgres.catalog import Catalog
from shared.postgres.role import Role, RoleName
from shared.schema_roles import (
    catalog_create_grant,
    catalog_create_role,
    read_write_schema,
    schema_roles,
)
from tests.pome_notation.examples import name, names

# The names are as in tests.pome_notation.examples.
CONFIG = Config(
    platform_name="platform",
    platform_short_name="slp",
    environment_slug="dev_",
    human_slug="human_",
    service_account_slug="serviceacc_",
)
CATALOG = "warehouse"
SCHEMAS = ("raw", "marts", "finance")
ENDS = datetime.now(UTC).replace(microsecond=0) + timedelta(days=300)
OTHER_CATALOG = "other"  # it exists, and is not declared
PIPELINE = name(short="serviceacc_pipeline")  # owns the schemas and their tables
# Each is only used by one test, so that the tests can run in any order.
PEOPLE: dict[str, tuple[str, ...]] = {
    "human_alice": ("analyst", "warehouse_raw_read"),
    "human_vera": (),
    "human_ivar": (),
    "human_moa": (),
    "human_sven": ("warehouse_raw_write",),
    "human_lisa": (),
    "human_karl": (),
    "human_eva": ("warehouse_raw_read",),
    "human_greta": (),
    "human_per": (),
    "human_tom": ("analyst",),
    "human_rune": ("analyst",),
    "human_hugo": ("analyst",),
}


def create_schemas(dsn: str) -> None:
    """As the pipeline, which may once a reconcile has made its role."""
    with psycopg.connect(dsn, dbname=CATALOG) as connection:
        connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(PIPELINE)))
        for schema in SCHEMAS:
            connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema))
            )


def _role(short: str, parents: tuple[str, ...]) -> Role:
    member_of = tuple(name(short=parent) for parent in parents)
    return Role(
        name=name(short=short),
        login=short.startswith(("human_", "serviceacc_")),
        member_of=member_of,
        member_until=dict.fromkeys(member_of, ENDS),
    )


def example_declaration(
    people: Mapping[str, tuple[str, ...]],
) -> ClusterDeclaration:
    local = names(cluster="local")
    access = (
        role
        for schema in SCHEMAS
        for role in schema_roles(names=local, catalog=CATALOG, schema=schema)
    )
    return ClusterDeclaration(
        name="local",
        config=CONFIG,
        roles=(
            *access,
            catalog_create_role(names=local, catalog=CATALOG),
            _role(short="analyst", parents=("warehouse_finance_read",)),
            _role(short="engineer", parents=("warehouse_marts_write",)),
            _role(short="serviceacc_pipeline", parents=("warehouse_create",)),
            *(_role(short=short, parents=parents) for short, parents in people.items()),
        ),
        catalogs=(
            Catalog(
                name=CATALOG,
                grants=(catalog_create_grant(names=local, catalog=CATALOG),),
                schemas=tuple(
                    read_write_schema(
                        names=local, catalog=CATALOG, schema=schema, owner=PIPELINE
                    )
                    for schema in SCHEMAS
                ),
            ),
        ),
    )


@dataclass(frozen=True)
class RoleInCluster:
    """A row of pg_roles, with what the role is a member of."""

    login: bool
    create_catalog: bool
    member_of: frozenset[str]


@dataclass(frozen=True)
class InCluster:
    """Looks in PostgreSQL itself, and not in what the app says."""

    dsn: str  # of a superuser

    def roles(self) -> dict[str, RoleInCluster]:
        with psycopg.connect(self.dsn) as connection:
            rows = connection.execute(
                """
                SELECT role.rolname, role.rolcanlogin, role.rolcreatedb,
                    array_remove(array_agg(parent.rolname::text), NULL)
                FROM pg_roles AS role
                LEFT JOIN pg_auth_members AS membership ON membership.member = role.oid
                LEFT JOIN pg_roles AS parent ON parent.oid = membership.roleid
                WHERE role.rolname LIKE 'slp\\_%'
                GROUP BY role.oid, role.rolname, role.rolcanlogin, role.rolcreatedb
                """
            ).fetchall()
        return {
            role: RoleInCluster(
                login=login, create_catalog=create, member_of=frozenset(parents)
            )
            for role, login, create, parents in rows
        }

    def can(
        self, role: RoleName, statement: sql.Composed, catalog: str = CATALOG
    ) -> bool:
        """Whether PostgreSQL lets the role do it in the catalog. Nothing of it stays."""
        with psycopg.connect(self.dsn, dbname=catalog) as connection:
            connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
            try:
                connection.execute(statement)
            except psycopg.errors.InsufficientPrivilege:
                return False
            finally:
                connection.rollback()
        return True

    def can_read(self, role: RoleName, schema: str) -> bool:
        table = sql.Identifier(schema, "item")
        return self.can(role=role, statement=sql.SQL("SELECT * FROM {}").format(table))

    def can_write(self, role: RoleName, schema: str) -> bool:
        table = sql.Identifier(schema, "item")
        return self.can(
            role=role, statement=sql.SQL("INSERT INTO {} VALUES (1)").format(table)
        )

    def can_create_schemas(self, role: RoleName, catalog: str = CATALOG) -> bool:
        return self.can(
            role=role,
            catalog=catalog,
            statement=sql.SQL("CREATE SCHEMA {}").format(sql.Identifier("own")),
        )

    def create_table_of(self, role: RoleName, table: str) -> None:
        """In the schema raw."""
        of_it = sql.Identifier("raw", table)
        with psycopg.connect(self.dsn, dbname=CATALOG) as connection:
            connection.execute(sql.SQL("CREATE TABLE {} (id int)").format(of_it))
            connection.execute(
                sql.SQL("ALTER TABLE {} OWNER TO {}").format(
                    of_it, sql.Identifier(role)
                )
            )

    def owner_of(self, table: str) -> str | None:
        """Of one in the schema raw."""
        with psycopg.connect(self.dsn, dbname=CATALOG) as connection:
            row = connection.execute(
                "SELECT tableowner FROM pg_tables "
                "WHERE schemaname = 'raw' AND tablename = %s",
                (table,),
            ).fetchone()
        return None if row is None else row[0]
