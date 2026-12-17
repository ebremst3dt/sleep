from __future__ import annotations
from dataclasses import dataclass, field
from enum import StrEnum
from typing import LiteralString
from psycopg import sql
from columns import column
from postgres.grants import grantee_sql, require_declared_grantees, require_grantee
from postgres.role import RoleName, require_role_name
from postgres.schema import Schema
from validation import (
    NonNegativeInt,
    connection_limit_sql,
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
        require_grantee(grantee=self.grantee, public=self.public)

    def grant_statement(self, catalog: str) -> sql.Composed:
        return sql.SQL("GRANT {} ON DATABASE {} TO {};").format(
            sql.SQL(", ").join(_PRIVILEGE_SQL[p] for p in sorted(self.privileges)),
            sql.Identifier(catalog),
            grantee_sql(grantee=self.grantee),
        )

    def revoke_statement(self, catalog: str) -> sql.Composed:
        return sql.SQL("REVOKE {} ON DATABASE {} FROM {};").format(
            sql.SQL(", ").join(_PRIVILEGE_SQL[p] for p in sorted(self.privileges)),
            sql.Identifier(catalog),
            grantee_sql(grantee=self.grantee),
        )


@dataclass(frozen=True)
class Catalog:
    """CREATE DATABASE. Catalog is the SQL-standard name; PostgreSQL's own syntax
    says DATABASE.

    Field metadata names the matching column in pg_database; see postgres_columns().
    """

    name: str = field(metadata=column(name="datname"))  # the name after CREATE DATABASE
    # OWNER in CREATE DATABASE. None = the role running the statement.
    owner: RoleName | None = field(default=None, metadata=column(name="datdba"))
    # ENCODING in CREATE DATABASE, such as UTF8. None = taken from the template.
    encoding: str | None = field(default=None, metadata=column(name="encoding"))
    # TEMPLATE in CREATE DATABASE: the catalog this one is copied from.
    # None = template1.
    template: str | None = None
    # CONNECTION LIMIT -1, which is how PostgreSQL writes "no limit".
    unlimited_connections: bool = True
    # CONNECTION LIMIT n: how many connections the catalog accepts at once.
    connection_limit: NonNegativeInt | None = field(
        default=None, metadata=column(name="datconnlimit")
    )
    # ALLOW_CONNECTIONS: when false, nobody can connect to the catalog.
    allow_connections: bool = field(default=True, metadata=column(name="datallowconn"))
    # IS_TEMPLATE: any role with CREATEDB may copy the catalog.
    is_template: bool = field(default=False, metadata=column(name="datistemplate"))
    # GRANT ... ON DATABASE
    grants: tuple[CatalogGrant, ...] = field(default=(), metadata=column(name="datacl"))
    # The schemas in the catalog that privileges are declared for, with CREATE SCHEMA
    # for one that is missing. Their statements run while connected to this catalog.
    schemas: tuple[Schema, ...] = ()
    comment: str | None = None  # COMMENT ON DATABASE

    def __post_init__(self) -> None:
        require_unique_names(
            kind="schema", names=(schema.name for schema in self.schemas)
        )
        postgres_connection_limit(
            unlimited=self.unlimited_connections, limit=self.connection_limit
        )
        require_declared_grantees(grantees=(grant.grantee for grant in self.grants))
        if self.owner is not None:
            require_role_name(name=self.owner)

    def require_no_public_grant(self) -> None:
        if any(grant.public for grant in self.grants):
            raise ValueError(
                f"catalog {self.name!r} has a public grant, "
                "but the config does not allow public"
            )
        public_schemas = [
            schema.name for schema in self.schemas if schema.has_public_grant()
        ]
        if public_schemas:
            raise ValueError(
                f"schema {public_schemas[0]!r} in catalog {self.name!r} "
                "has a public grant, but the config does not allow public"
            )

    def grant_catalog_statements(self) -> list[sql.Composed]:
        return [grant.grant_statement(catalog=self.name) for grant in self.grants]

    def grant_schema_statements(self) -> list[sql.Composed]:
        """Every schema in schemas must exist when these run."""
        return [
            statement
            for schema in self.schemas
            for statement in schema.grant_statements()
        ]

    def create_catalog_statements(self) -> list[sql.Composed]:
        """CREATE DATABASE cannot run inside a transaction, so autocommit must be used."""

        def option(template: LiteralString, value: str | int | bool) -> sql.Composed:
            return sql.SQL(template).format(sql.Literal(value))

        connection_limit = postgres_connection_limit(
            unlimited=self.unlimited_connections, limit=self.connection_limit
        )
        options: list[sql.Composable] = []
        if self.owner is not None:
            options.append(sql.SQL("OWNER = {}").format(sql.Identifier(self.owner)))
        if self.encoding is not None:
            options.append(option(template="ENCODING = {}", value=self.encoding))
        if self.template is not None:
            template = sql.Identifier(self.template)
            options.append(sql.SQL("TEMPLATE = {}").format(template))
        options += [
            sql.SQL("CONNECTION LIMIT = {}").format(
                connection_limit_sql(limit=connection_limit)
            ),
            option(template="ALLOW_CONNECTIONS = {}", value=self.allow_connections),
            option(template="IS_TEMPLATE = {}", value=self.is_template),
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
            for statement in schema.create_statements(if_not_exists=if_not_exists)
        ]

    def drop_schema_statements(
        self, if_exists: bool = False, cascade: bool = False
    ) -> list[sql.Composed]:
        return [
            schema.drop_statement(if_exists=if_exists, cascade=cascade)
            for schema in self.schemas
        ]
