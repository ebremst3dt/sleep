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
        require_grantee(grantee=self.grantee, public=self.public)

    def grant_statement(self, schema: str) -> sql.Composed:
        return sql.SQL("GRANT {} ON SCHEMA {} TO {}{};").format(
            sql.SQL(", ").join(_PRIVILEGE_SQL[p] for p in sorted(self.privileges)),
            sql.Identifier(schema),
            grantee_sql(grantee=self.grantee),
            sql.SQL(" WITH GRANT OPTION" if self.with_grant_option else ""),
        )

    def revoke_statement(self, schema: str) -> sql.Composed:
        return sql.SQL("REVOKE {} ON SCHEMA {} FROM {};").format(
            sql.SQL(", ").join(_PRIVILEGE_SQL[p] for p in sorted(self.privileges)),
            sql.Identifier(schema),
            grantee_sql(grantee=self.grantee),
        )


@dataclass(frozen=True)
class Schema:
    """CREATE SCHEMA: a namespace for tables inside one catalog, with the GRANT and
    ALTER DEFAULT PRIVILEGES statements for it and for its tables and sequences.

    A schema is usually created by the pipeline that fills it, and then only the
    grants here are used. A plan creates a schema that is missing only when the
    config's create_schemas is set.

    PostgreSQL can only grant on future tables per role that creates them, so every
    role that creates tables in the schema has to be the owner or be listed in
    table_creators. Tables created by any other role are not covered until the
    grants are made again.

    Field metadata names the matching column in pg_namespace.
    """

    name: str = field(metadata=column(name="nspname"))  # the name after CREATE SCHEMA
    # AUTHORIZATION in CREATE SCHEMA: used when the schema is created, and never
    # changed on a schema that exists. None = the role running the statement.
    owner: RoleName | None = field(default=None, metadata=column(name="nspowner"))
    # FOR ROLE in ALTER DEFAULT PRIVILEGES: the roles, besides the owner, whose
    # future tables are covered.
    table_creators: tuple[RoleName, ...] = ()
    # GRANT ... ON SCHEMA
    grants: tuple[SchemaGrant, ...] = field(default=(), metadata=column(name="nspacl"))
    table_grants: tuple[TableGrant, ...] = ()  # GRANT ... ON ALL TABLES IN SCHEMA
    # GRANT ... ON ALL SEQUENCES IN SCHEMA
    sequence_grants: tuple[SequenceGrant, ...] = ()
    comment: str | None = None  # COMMENT ON SCHEMA, set when the schema is created

    def __post_init__(self) -> None:
        if self.owner is None and not self.table_creators:
            raise ValueError(
                f"schema {self.name!r} needs an owner or at least one table creator"
            )
        require_unique_names(kind="table creator", names=self.table_creators)
        for creator in self.creators():
            require_role_name(name=creator)
        require_declared_grantees(
            grantees=(
                grant.grantee
                for grant in (*self.grants, *self.table_grants, *self.sequence_grants)
            )
        )

    def creators(self) -> tuple[RoleName, ...]:
        """The roles whose future tables and sequences get the grants: the owner,
        then the table creators."""
        others = tuple(name for name in self.table_creators if name != self.owner)
        return others if self.owner is None else (self.owner, *others)

    def has_public_grant(self) -> bool:
        return any(
            grant.public
            for grant in (*self.grants, *self.table_grants, *self.sequence_grants)
        )

    def create_statement(self, if_not_exists: bool = False) -> sql.Composed:
        """Only CREATE SCHEMA, without the grants and the comment."""
        return sql.SQL("CREATE SCHEMA {}{}{};").format(
            sql.SQL("IF NOT EXISTS " if if_not_exists else ""),
            sql.Identifier(self.name),
            sql.SQL(" AUTHORIZATION {}").format(sql.Identifier(self.owner))
            if self.owner is not None
            else sql.SQL(""),
        )

    def comment_statement(self) -> sql.Composed:
        """A comment of None removes the one the schema has."""
        comment = sql.SQL("NULL") if self.comment is None else sql.Literal(self.comment)
        return sql.SQL("COMMENT ON SCHEMA {} IS {};").format(
            sql.Identifier(self.name), comment
        )

    def create_statements(self, if_not_exists: bool = False) -> list[sql.Composed]:
        statements = [
            self.create_statement(if_not_exists=if_not_exists),
            *self.grant_statements(),
        ]
        if self.comment is not None:
            statements.append(self.comment_statement())
        return statements

    def grant_statements(self) -> list[sql.Composed]:
        """Safe to run again: granting what is already granted changes nothing. The
        schema must exist. Table and sequence grants cover what exists when they
        run, plus, through default privileges, what the creators create later."""
        object_grants = (*self.table_grants, *self.sequence_grants)
        return [
            *(grant.grant_statement(schema=self.name) for grant in self.grants),
            *(grant.grant_statement(schema=self.name) for grant in object_grants),
            *(
                grant.default_privileges_statement(schema=self.name, creator=creator)
                for creator in self.creators()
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
