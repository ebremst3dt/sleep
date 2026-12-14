from __future__ import annotations
from dataclasses import dataclass, field
from enum import StrEnum
from psycopg import sql
from columns import column
from postgres.grants import (
    SequenceGrant,
    TableGrant,
    grantee_sql,
    require_declared_grantees,
    require_grantee,
)
from postgres.role import RoleName, require_role_name
from validation import require_unique_names


class SchemaPrivilege(StrEnum):
    """The privilege keywords of GRANT ... ON SCHEMA."""

    USAGE = "USAGE"  # reach the objects in the schema at all
    CREATE = "CREATE"  # create tables and other objects in the schema


_PRIVILEGE_SQL = {
    SchemaPrivilege.USAGE: sql.SQL("USAGE"),
    SchemaPrivilege.CREATE: sql.SQL("CREATE"),
}


@dataclass(frozen=True)
class SchemaGrant:
    """GRANT ... ON SCHEMA: a privilege on the schema itself, not on its tables."""

    privileges: frozenset[SchemaPrivilege]  # the keywords between GRANT and ON
    grantee: RoleName | None = None  # TO role
    # TO PUBLIC: every role that can connect, now and in future.
    public: bool = False
    # WITH GRANT OPTION: the grantee may grant the privilege on to others.
    with_grant_option: bool = False

    def __post_init__(self) -> None:
        require_grantee(self.grantee, self.public)

    def grant_statement(self, schema: str) -> sql.Composed:
        return sql.SQL("GRANT {} ON SCHEMA {} TO {}{};").format(
            sql.SQL(", ").join(_PRIVILEGE_SQL[p] for p in sorted(self.privileges)),
            sql.Identifier(schema),
            grantee_sql(self.grantee),
            sql.SQL(" WITH GRANT OPTION" if self.with_grant_option else ""),
        )

    def revoke_statement(self, schema: str) -> sql.Composed:
        return sql.SQL("REVOKE {} ON SCHEMA {} FROM {};").format(
            sql.SQL(", ").join(_PRIVILEGE_SQL[p] for p in sorted(self.privileges)),
            sql.Identifier(schema),
            grantee_sql(self.grantee),
        )


@dataclass(frozen=True)
class Schema:
    """CREATE SCHEMA: a namespace for tables inside one catalog.

    Field metadata names the matching column in pg_namespace.
    """

    name: str = field(metadata=column("nspname"))  # the name after CREATE SCHEMA
    # AUTHORIZATION in CREATE SCHEMA. None = the role running the statement.
    owner: RoleName | None = field(default=None, metadata=column("nspowner"))
    # GRANT ... ON SCHEMA
    grants: tuple[SchemaGrant, ...] = field(default=(), metadata=column("nspacl"))
    table_grants: tuple[TableGrant, ...] = ()  # GRANT ... ON ALL TABLES IN SCHEMA
    # GRANT ... ON ALL SEQUENCES IN SCHEMA
    sequence_grants: tuple[SequenceGrant, ...] = ()
    comment: str | None = None  # COMMENT ON SCHEMA

    def __post_init__(self) -> None:
        if self.owner is not None:
            require_role_name(self.owner)
        require_declared_grantees(
            grant.grantee
            for grant in (*self.grants, *self.table_grants, *self.sequence_grants)
        )

    def has_public_grant(self) -> bool:
        return any(
            grant.public
            for grant in (*self.grants, *self.table_grants, *self.sequence_grants)
        )

    def create_statements(self, if_not_exists: bool = False) -> list[sql.Composed]:
        identifier = sql.Identifier(self.name)
        statements = [
            sql.SQL("CREATE SCHEMA {}{}{};").format(
                sql.SQL("IF NOT EXISTS " if if_not_exists else ""),
                identifier,
                sql.SQL(" AUTHORIZATION {}").format(sql.Identifier(self.owner))
                if self.owner is not None
                else sql.SQL(""),
            )
        ]
        statements += self.grant_statements()
        if self.comment is not None:
            statements.append(
                sql.SQL("COMMENT ON SCHEMA {} IS {};").format(
                    identifier, sql.Literal(self.comment)
                )
            )
        return statements

    def grant_statements(self) -> list[sql.Composed]:
        """Table and sequence grants cover what exists when they run, plus, through
        default privileges, what the schema owner creates later.
        """
        object_grants = (*self.table_grants, *self.sequence_grants)
        return [
            *(grant.grant_statement(self.name) for grant in self.grants),
            *(grant.grant_statement(self.name) for grant in object_grants),
            *(
                grant.default_privileges_statement(self.name, self.owner)
                for grant in object_grants
            ),
        ]

    def drop_statement(
        self, if_exists: bool = False, cascade: bool = False
    ) -> sql.Composed:
        """Without cascade, PostgreSQL refuses to drop a schema that still contains
        objects. With cascade, everything in the schema is dropped with it.
        """
        return sql.SQL("DROP SCHEMA {}{}{};").format(
            sql.SQL("IF EXISTS " if if_exists else ""),
            sql.Identifier(self.name),
            sql.SQL(" CASCADE" if cascade else ""),
        )


@dataclass(frozen=True)
class SchemaGrants:
    """No single PostgreSQL object: the GRANT and ALTER DEFAULT PRIVILEGES statements
    for one schema that already exists and for its tables and sequences.

    PostgreSQL can only grant on future tables per role that creates them, so every
    role that creates tables in the schema has to be listed in table_creators. Tables
    created by any other role are not covered until grant_statements() is run again.
    """

    schema: str  # the schema named after ON SCHEMA and IN SCHEMA
    # FOR ROLE in ALTER DEFAULT PRIVILEGES: whose future tables are covered.
    table_creators: tuple[RoleName, ...]
    schema_grants: tuple[SchemaGrant, ...] = ()  # GRANT ... ON SCHEMA
    table_grants: tuple[TableGrant, ...] = ()  # GRANT ... ON ALL TABLES IN SCHEMA
    # GRANT ... ON ALL SEQUENCES IN SCHEMA
    sequence_grants: tuple[SequenceGrant, ...] = ()

    def __post_init__(self) -> None:
        if not self.table_creators:
            raise ValueError(f"schema {self.schema!r} needs at least one table creator")
        require_unique_names("table creator", self.table_creators)
        for creator in self.table_creators:
            require_role_name(creator)
        require_declared_grantees(
            grant.grantee
            for grant in (
                *self.schema_grants,
                *self.table_grants,
                *self.sequence_grants,
            )
        )

    def has_public_grant(self) -> bool:
        return any(
            grant.public
            for grant in (
                *self.schema_grants,
                *self.table_grants,
                *self.sequence_grants,
            )
        )

    def grant_statements(self) -> list[sql.Composed]:
        """Safe to run again: granting what is already granted changes nothing."""
        object_grants = (*self.table_grants, *self.sequence_grants)
        return [
            *(grant.grant_statement(self.schema) for grant in self.schema_grants),
            *(grant.grant_statement(self.schema) for grant in object_grants),
            *(
                grant.default_privileges_statement(self.schema, creator)
                for creator in self.table_creators
                for grant in object_grants
            ),
        ]
