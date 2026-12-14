from __future__ import annotations
from dataclasses import dataclass, field
from enum import StrEnum
from typing import LiteralString
from psycopg import sql
from columns import column
from postgres.grants import grantee_sql, require_declared_grantees, require_grantee
from postgres.role import RoleName, require_role_name
from postgres.schema import Schema, SchemaGrants
from validation import (
    NonNegativeInt,
    postgres_connection_limit,
    require_unique_names,
)


class CatalogPrivilege(StrEnum):
    """The privilege keywords of GRANT ... ON DATABASE."""

    CREATE = "CREATE"  # create schemas in the catalog
    CONNECT = "CONNECT"  # connect to the catalog; PUBLIC has it by default
    TEMPORARY = "TEMPORARY"  # create temporary tables; PUBLIC has it by default


_PRIVILEGE_SQL = {
    CatalogPrivilege.CREATE: sql.SQL("CREATE"),
    CatalogPrivilege.CONNECT: sql.SQL("CONNECT"),
    CatalogPrivilege.TEMPORARY: sql.SQL("TEMPORARY"),
}


@dataclass(frozen=True)
class CatalogGrant:
    """GRANT ... ON DATABASE: a privilege on the catalog itself."""

    privileges: frozenset[CatalogPrivilege]  # the keywords between GRANT and ON
    grantee: RoleName | None = None  # TO role
    # TO PUBLIC: every role that can connect, now and in future.
    public: bool = False

    def __post_init__(self) -> None:
        require_grantee(self.grantee, self.public)

    def grant_statement(self, catalog: str) -> sql.Composed:
        return sql.SQL("GRANT {} ON DATABASE {} TO {};").format(
            sql.SQL(", ").join(_PRIVILEGE_SQL[p] for p in sorted(self.privileges)),
            sql.Identifier(catalog),
            grantee_sql(self.grantee),
        )

    def revoke_statement(self, catalog: str) -> sql.Composed:
        return sql.SQL("REVOKE {} ON DATABASE {} FROM {};").format(
            sql.SQL(", ").join(_PRIVILEGE_SQL[p] for p in sorted(self.privileges)),
            sql.Identifier(catalog),
            grantee_sql(self.grantee),
        )


@dataclass(frozen=True)
class Catalog:
    """CREATE DATABASE. Catalog is the SQL-standard name; PostgreSQL's own syntax
    says DATABASE.

    Field metadata names the matching column in pg_database; see postgres_columns().
    """

    name: str = field(metadata=column("datname"))  # the name after CREATE DATABASE
    # OWNER in CREATE DATABASE. None = the role running the statement.
    owner: RoleName | None = field(default=None, metadata=column("datdba"))
    # ENCODING in CREATE DATABASE, such as UTF8. None = taken from the template.
    encoding: str | None = field(default=None, metadata=column("encoding"))
    # TEMPLATE in CREATE DATABASE: the catalog this one is copied from.
    # None = template1.
    template: str | None = None
    # CONNECTION LIMIT -1, which is how PostgreSQL writes "no limit".
    unlimited_connections: bool = True
    # CONNECTION LIMIT n: how many connections the catalog accepts at once.
    connection_limit: NonNegativeInt | None = field(
        default=None, metadata=column("datconnlimit")
    )
    # ALLOW_CONNECTIONS: when false, nobody can connect to the catalog.
    allow_connections: bool = field(default=True, metadata=column("datallowconn"))
    # IS_TEMPLATE: any role with CREATEDB may copy the catalog.
    is_template: bool = field(default=False, metadata=column("datistemplate"))
    # GRANT ... ON DATABASE
    grants: tuple[CatalogGrant, ...] = field(default=(), metadata=column("datacl"))
    schemas: tuple[Schema, ...] = ()  # CREATE SCHEMA, run while connected to it
    # GRANT and ALTER DEFAULT PRIVILEGES for schemas that already exist; run while
    # connected to this catalog.
    schema_grants: tuple[SchemaGrants, ...] = ()
    comment: str | None = None  # COMMENT ON DATABASE

    def __post_init__(self) -> None:
        require_unique_names("schema", (schema.name for schema in self.schemas))
        require_unique_names(
            "schema grants", (grants.schema for grants in self.schema_grants)
        )
        postgres_connection_limit(self.unlimited_connections, self.connection_limit)
        require_declared_grantees(grant.grantee for grant in self.grants)
        if self.owner is not None:
            require_role_name(self.owner)

    def require_no_public_grant(self) -> None:
        if any(grant.public for grant in self.grants):
            raise ValueError(
                f"catalog {self.name!r} has a public grant, "
                "but the config does not allow public"
            )
        public_schemas = [
            *(schema.name for schema in self.schemas if schema.has_public_grant()),
            *(
                grants.schema
                for grants in self.schema_grants
                if grants.has_public_grant()
            ),
        ]
        if public_schemas:
            raise ValueError(
                f"schema {public_schemas[0]!r} in catalog {self.name!r} "
                "has a public grant, but the config does not allow public"
            )

    def grant_catalog_statements(self) -> list[sql.Composed]:
        return [grant.grant_statement(self.name) for grant in self.grants]

    def grant_schema_statements(self) -> list[sql.Composed]:
        """Every schema named in schema_grants must exist when these run."""
        return [
            statement
            for grants in self.schema_grants
            for statement in grants.grant_statements()
        ]

    def create_catalog_statements(self) -> list[sql.Composed]:
        """CREATE DATABASE cannot run inside a transaction, so autocommit must be used."""

        def option(template: LiteralString, value: str | int | bool) -> sql.Composed:
            return sql.SQL(template).format(sql.Literal(value))

        connection_limit = postgres_connection_limit(
            self.unlimited_connections, self.connection_limit
        )
        options: list[sql.Composable] = []
        if self.owner is not None:
            options.append(sql.SQL("OWNER = {}").format(sql.Identifier(self.owner)))
        if self.encoding is not None:
            options.append(option("ENCODING = {}", self.encoding))
        if self.template is not None:
            template = sql.Identifier(self.template)
            options.append(sql.SQL("TEMPLATE = {}").format(template))
        options += [
            option("CONNECTION LIMIT = {}", connection_limit),
            option("ALLOW_CONNECTIONS = {}", self.allow_connections),
            option("IS_TEMPLATE = {}", self.is_template),
        ]

        identifier = sql.Identifier(self.name)
        statements = [
            sql.SQL("CREATE DATABASE {} WITH {};").format(
                identifier, sql.SQL(" ").join(options)
            )
        ]
        if self.comment is not None:
            statements.append(
                sql.SQL("COMMENT ON DATABASE {} IS {};").format(
                    identifier, sql.Literal(self.comment)
                )
            )
        return statements

    def drop_catalog_statement(
        self, if_exists: bool = False, force: bool = False
    ) -> sql.Composed:
        """DROP DATABASE cannot run inside a transaction, so autocommit must be used.

        It also cannot run on a connection to this catalog. With force, other
        sessions connected to the catalog are terminated first (PostgreSQL 13+).
        """
        return sql.SQL("DROP DATABASE {}{}{};").format(
            sql.SQL("IF EXISTS " if if_exists else ""),
            sql.Identifier(self.name),
            sql.SQL(" WITH (FORCE)" if force else ""),
        )

    def create_schema_statements(
        self, if_not_exists: bool = False
    ) -> list[sql.Composed]:
        return [
            statement
            for schema in self.schemas
            for statement in schema.create_statements(if_not_exists)
        ]

    def drop_schema_statements(
        self, if_exists: bool = False, cascade: bool = False
    ) -> list[sql.Composed]:
        return [schema.drop_statement(if_exists, cascade) for schema in self.schemas]
