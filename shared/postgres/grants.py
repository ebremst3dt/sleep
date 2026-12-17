from __future__ import annotations
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from psycopg import sql
from shared.postgres.constants import PostgresConstants
from shared.postgres.role import RoleName, require_role_name


class TablePrivilege(StrEnum):
    """The privilege keywords of GRANT ... ON TABLE."""

    SELECT = "SELECT"
    INSERT = "INSERT"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    TRUNCATE = "TRUNCATE"  # empty the table
    REFERENCES = "REFERENCES"  # create a foreign key that points at the table
    TRIGGER = "TRIGGER"  # create a trigger on the table
    # VACUUM, ANALYZE, REINDEX, REFRESH MATERIALIZED VIEW, CLUSTER and LOCK TABLE.
    MAINTAIN = "MAINTAIN"


class SequencePrivilege(StrEnum):
    """The privilege keywords of GRANT ... ON SEQUENCE."""

    USAGE = "USAGE"  # nextval and currval: what an insert with a serial id needs
    SELECT = "SELECT"  # currval, and reading the sequence like a table
    UPDATE = "UPDATE"  # nextval and setval


_TABLE_SQL = {
    TablePrivilege.SELECT: sql.SQL("SELECT"),
    TablePrivilege.INSERT: sql.SQL("INSERT"),
    TablePrivilege.UPDATE: sql.SQL("UPDATE"),
    TablePrivilege.DELETE: sql.SQL("DELETE"),
    TablePrivilege.TRUNCATE: sql.SQL("TRUNCATE"),
    TablePrivilege.REFERENCES: sql.SQL("REFERENCES"),
    TablePrivilege.TRIGGER: sql.SQL("TRIGGER"),
    TablePrivilege.MAINTAIN: sql.SQL("MAINTAIN"),
}
_SEQUENCE_SQL = {
    SequencePrivilege.USAGE: sql.SQL("USAGE"),
    SequencePrivilege.SELECT: sql.SQL("SELECT"),
    SequencePrivilege.UPDATE: sql.SQL("UPDATE"),
}


def require_grantee(grantee: RoleName | None, public: bool) -> None:
    """Raises unless the grant goes to exactly one of a role or PUBLIC."""
    if public and grantee is not None:
        raise ValueError(f"grant is public, so grantee {grantee!r} must not be set")
    if not public and grantee is None:
        raise ValueError("grant needs a grantee, or public=True")
    if grantee is not None and grantee.lower() == PostgresConstants.PUBLIC:
        raise ValueError("PUBLIC is not a role; use public=True")


def require_declared_grantees(grantees: Iterable[RoleName | None]) -> None:
    """Raises unless every grantee is PUBLIC or passes require_role_name."""
    for grantee in grantees:
        if grantee is not None:
            require_role_name(name=grantee)


def grantee_sql(grantee: RoleName | None) -> sql.Composable:
    """The quoted role name, or the bare keyword PUBLIC when there is no grantee."""
    return sql.SQL("PUBLIC") if grantee is None else sql.Identifier(grantee)


def _grant_on_all(
    privileges: sql.Composed, kind: sql.SQL, schema: str, grantee: sql.Composable
) -> sql.Composed:
    """A grant on every table or sequence that exists in the schema right now."""
    return sql.SQL("GRANT {} ON ALL {} IN SCHEMA {} TO {};").format(
        privileges, kind, sql.Identifier(schema), grantee
    )


def _revoke_on_all(
    privileges: sql.Composed, kind: sql.SQL, schema: str, grantee: sql.Composable
) -> sql.Composed:
    """Takes a grant back on every table or sequence that exists in the schema."""
    return sql.SQL("REVOKE {} ON ALL {} IN SCHEMA {} FROM {};").format(
        privileges, kind, sql.Identifier(schema), grantee
    )


def _default_privileges(
    privileges: sql.Composed,
    kind: sql.SQL,
    schema: str,
    grantee: sql.Composable,
    creator: RoleName | None,
) -> sql.Composed:
    """A grant on the tables or sequences that creator makes in the schema later."""
    for_role = (
        sql.SQL("FOR ROLE {} ").format(sql.Identifier(creator))
        if creator is not None
        else sql.SQL("")
    )
    return sql.SQL(
        "ALTER DEFAULT PRIVILEGES {}IN SCHEMA {} GRANT {} ON {} TO {};"
    ).format(for_role, sql.Identifier(schema), privileges, kind, grantee)


def _revoke_default_privileges(
    privileges: sql.Composed,
    kind: sql.SQL,
    schema: str,
    grantee: sql.Composable,
    creator: RoleName,
) -> sql.Composed:
    """Revokes a grant on what creator makes in the schema later."""
    return sql.SQL(
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} REVOKE {} ON {} FROM {};"
    ).format(sql.Identifier(creator), sql.Identifier(schema), privileges, kind, grantee)


@dataclass(frozen=True)
class TableGrant:
    """GRANT ... ON ALL TABLES IN SCHEMA, and for tables created later ALTER DEFAULT
    PRIVILEGES ... GRANT ... ON TABLES."""

    privileges: frozenset[TablePrivilege]  # the keywords between GRANT and ON
    grantee: RoleName | None = None  # TO role
    # TO PUBLIC: every role that can connect, now and in future.
    public: bool = False

    def __post_init__(self) -> None:
        """Rejects a grant that names both a grantee and PUBLIC, or neither."""
        require_grantee(grantee=self.grantee, public=self.public)

    def _grantee(self) -> sql.Composable:
        """Who the grant goes to, as it is written in a statement."""
        return grantee_sql(grantee=self.grantee)

    def _privileges(self) -> sql.Composed:
        """The privileges as a comma-separated list, in a fixed order."""
        return sql.SQL(", ").join(_TABLE_SQL[p] for p in sorted(self.privileges))

    def grant_statement(self, schema: str) -> sql.Composed:
        """Only covers the tables that exist in the schema when it runs."""
        return _grant_on_all(
            privileges=self._privileges(),
            kind=sql.SQL("TABLES"),
            schema=schema,
            grantee=self._grantee(),
        )

    def default_privileges_statement(
        self, schema: str, creator: RoleName | None
    ) -> sql.Composed:
        """Covers tables that creator, or with no creator the role that runs it,
        creates in the schema from now on."""
        return _default_privileges(
            privileges=self._privileges(),
            kind=sql.SQL("TABLES"),
            schema=schema,
            grantee=self._grantee(),
            creator=creator,
        )

    def revoke_statement(self, schema: str) -> sql.Composed:
        """Only covers the tables that exist in the schema when it runs."""
        return _revoke_on_all(
            privileges=self._privileges(),
            kind=sql.SQL("TABLES"),
            schema=schema,
            grantee=self._grantee(),
        )

    def revoke_default_privileges_statement(
        self, schema: str, creator: RoleName
    ) -> sql.Composed:
        """Stops covering tables that creator creates in the schema from now on."""
        return _revoke_default_privileges(
            privileges=self._privileges(),
            kind=sql.SQL("TABLES"),
            schema=schema,
            grantee=self._grantee(),
            creator=creator,
        )


@dataclass(frozen=True)
class SequenceGrant:
    """GRANT ... ON ALL SEQUENCES IN SCHEMA, and for sequences created later ALTER
    DEFAULT PRIVILEGES ... GRANT ... ON SEQUENCES."""

    privileges: frozenset[SequencePrivilege]  # the keywords between GRANT and ON
    grantee: RoleName | None = None  # TO role
    # TO PUBLIC: every role that can connect, now and in future.
    public: bool = False

    def __post_init__(self) -> None:
        """Rejects a grant that names both a grantee and PUBLIC, or neither."""
        require_grantee(grantee=self.grantee, public=self.public)

    def _grantee(self) -> sql.Composable:
        """Who the grant goes to, as it is written in a statement."""
        return grantee_sql(grantee=self.grantee)

    def _privileges(self) -> sql.Composed:
        """The privileges as a comma-separated list, in a fixed order."""
        return sql.SQL(", ").join(_SEQUENCE_SQL[p] for p in sorted(self.privileges))

    def grant_statement(self, schema: str) -> sql.Composed:
        """Only covers the sequences that exist in the schema when it runs."""
        return _grant_on_all(
            privileges=self._privileges(),
            kind=sql.SQL("SEQUENCES"),
            schema=schema,
            grantee=self._grantee(),
        )

    def default_privileges_statement(
        self, schema: str, creator: RoleName | None
    ) -> sql.Composed:
        """Covers sequences that creator, or with no creator the role that runs it,
        creates in the schema from now on."""
        return _default_privileges(
            privileges=self._privileges(),
            kind=sql.SQL("SEQUENCES"),
            schema=schema,
            grantee=self._grantee(),
            creator=creator,
        )

    def revoke_statement(self, schema: str) -> sql.Composed:
        """Only covers the sequences that exist in the schema when it runs."""
        return _revoke_on_all(
            privileges=self._privileges(),
            kind=sql.SQL("SEQUENCES"),
            schema=schema,
            grantee=self._grantee(),
        )

    def revoke_default_privileges_statement(
        self, schema: str, creator: RoleName
    ) -> sql.Composed:
        """Stops covering sequences that creator creates in the schema from now on."""
        return _revoke_default_privileges(
            privileges=self._privileges(),
            kind=sql.SQL("SEQUENCES"),
            schema=schema,
            grantee=self._grantee(),
            creator=creator,
        )
