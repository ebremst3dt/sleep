from __future__ import annotations
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
import re
from typing import LiteralString
from psycopg import sql
from columns import column
from postgres.constants import PostgresConstants
from validation import (
    NonNegativeInt,
    connection_limit_sql,
    postgres_connection_limit,
)


# This library's own rule, stricter than PostgreSQL, which accepts anything inside
# double quotes.
_ALLOWED = re.compile(r"[a-z][a-z0-9_]*")


class RoleName(str):
    """rolname in pg_roles: the identifier a role is created and granted to by.

    A plain str is not accepted where a RoleName is expected, so a role name is
    always built on purpose. Any name is accepted here, because a name read from the
    cluster can be anything PostgreSQL allows; what is declared is checked with
    require_role_name. It is always written inside double quotes.
    """

    __slots__ = ()

    @classmethod
    def __get_pydantic_core_schema__(cls, source: object, handler: object) -> object:
        """Lets pydantic, which the API uses, read and write a RoleName as a string.
        pydantic is only imported when it asks."""
        from pydantic_core import core_schema

        return core_schema.no_info_after_validator_function(
            cls, core_schema.str_schema()
        )


def require_role_name(name: object) -> None:
    """Raises unless name is a RoleName that follows this library's rule for the
    roles it declares: only lowercase letters, digits and underscores, starting with
    a letter, and not a name PostgreSQL reserves. That is stricter than PostgreSQL,
    which accepts anything inside double quotes."""
    if not isinstance(name, RoleName):
        raise TypeError(f"role name {name!r} must be a RoleName, not a str")
    problem = role_name_problem(name=name)
    if problem is not None:
        raise ValueError(problem)


def role_name_problem(name: RoleName) -> str | None:
    """Why require_role_name does not accept the name. None = it does."""
    if not _ALLOWED.fullmatch(name):
        return (
            f"role name {name!r} must start with a lowercase letter and contain "
            "only lowercase letters, digits and underscores"
        )
    limit = PostgresConstants.MAX_IDENTIFIER_BYTES
    if len(name.encode()) > limit:
        return f"role name {name!r} is longer than {limit} bytes"
    if name == PostgresConstants.PUBLIC or name.startswith(
        PostgresConstants.RESERVED_ROLE_PREFIX
    ):
        return f"role name {name!r} is reserved by PostgreSQL"
    return None


class RoleAttribute(StrEnum):
    """The options after WITH in CREATE ROLE and ALTER ROLE that this library sets.
    Each value is the name of the Role field the option is written from."""

    SUPERUSER = "superuser"  # SUPERUSER / NOSUPERUSER
    INHERIT = "inherit"  # INHERIT / NOINHERIT
    CREATE_ROLE = "create_role"  # CREATEROLE / NOCREATEROLE
    CREATE_CATALOG = "create_catalog"  # CREATEDB / NOCREATEDB
    LOGIN = "login"  # LOGIN / NOLOGIN
    REPLICATION = "replication"  # REPLICATION / NOREPLICATION
    BYPASS_RLS = "bypass_rls"  # BYPASSRLS / NOBYPASSRLS
    CONNECTION_LIMIT = "connection_limit"  # CONNECTION LIMIT
    VALID_UNTIL = "valid_until"  # VALID UNTIL
    HASHED_PASSWORD = "hashed_password"  # PASSWORD


@dataclass(frozen=True)
class Role:
    """CREATE ROLE: a user, a service account and a group are all roles.

    Defaults match what CREATE ROLE gives you when no options are specified.

    Used both for a role that is declared and for one read from the cluster: see
    reconciling.reading.state.ClusterState. One that was read never has a password, which is
    not read.

    Field metadata names the matching column in pg_roles; see postgres_columns().
    """

    # The name after CREATE ROLE.
    name: RoleName = field(metadata=column(name="rolname"))
    # SUPERUSER / NOSUPERUSER: skips every permission check.
    superuser: bool = field(default=False, metadata=column(name="rolsuper"))
    # INHERIT / NOINHERIT: uses the privileges of the roles it is a member of
    # without having to SET ROLE to them.
    inherit: bool = field(default=True, metadata=column(name="rolinherit"))
    # CREATEROLE / NOCREATEROLE: may create roles and manage the ones it created.
    create_role: bool = field(default=False, metadata=column(name="rolcreaterole"))
    # CREATEDB / NOCREATEDB: may create catalogs.
    create_catalog: bool = field(default=False, metadata=column(name="rolcreatedb"))
    # LOGIN / NOLOGIN: may connect. Without it the role only serves as a group.
    # In a ClusterDeclaration, the name of a role that can log in must say whether it is a human
    # or a service account; see role_names.RoleNames.
    login: bool = field(default=False, metadata=column(name="rolcanlogin"))
    # REPLICATION / NOREPLICATION: may start streaming replication.
    replication: bool = field(default=False, metadata=column(name="rolreplication"))
    # BYPASSRLS / NOBYPASSRLS: is not restricted by row-level security policies.
    bypass_rls: bool = field(default=False, metadata=column(name="rolbypassrls"))
    # CONNECTION LIMIT -1, which is how PostgreSQL writes "no limit".
    unlimited_connections: bool = True
    # CONNECTION LIMIT n: how many connections the role may have open at once.
    connection_limit: NonNegativeInt | None = field(
        default=None, metadata=column(name="rolconnlimit")
    )
    # PASSWORD '...'. A SCRAM-SHA-256 hash, never plain text; see
    # postgres.password.hash_password.
    hashed_password: str | None = field(
        default=None, repr=False, metadata=column(name="rolpassword")
    )
    # VALID UNTIL '...': the password stops working after this time.
    valid_until: datetime | None = field(
        default=None, metadata=column(name="rolvaliduntil")
    )
    # ALTER ROLE ... SET; use a tuple for list-valued settings like search_path.
    config: dict[str, str | tuple[str, ...]] = field(
        default_factory=dict, metadata=column(name="rolconfig")
    )
    # IN ROLE in CREATE ROLE, or GRANT role TO this role afterwards; stored in
    # pg_auth_members. The role gets everything these roles have. A role read from
    # the cluster can be a member of any role, such as pg_monitor; a ClusterDeclaration only
    # accepts declared roles whose parents pass require_role_name.
    member_of: tuple[RoleName, ...] = ()
    # No PostgreSQL equivalent: when a membership in member_of ends. A role that is not
    # here has no end date. A plan leaves out a membership that has ended, and so
    # revokes it. Not written by create_statements.
    member_until: dict[RoleName, datetime] = field(default_factory=dict)
    comment: str | None = None  # COMMENT ON ROLE

    def __post_init__(self) -> None:
        postgres_connection_limit(
            unlimited=self.unlimited_connections, limit=self.connection_limit
        )
        # Only that they are RoleNames: a role read from the cluster can have any
        # name. A ClusterDeclaration checks the names of declared roles with require_role_name.
        for name in (self.name, *self.member_of):
            if not isinstance(name, RoleName):
                raise TypeError(f"role name {name!r} must be a RoleName, not a str")
        for parent, until in self.member_until.items():
            if parent not in self.member_of:
                raise ValueError(
                    f"role {self.name!r}: member_until has {parent!r}, which is not in "
                    "member_of"
                )
            if until.tzinfo is None:
                raise ValueError(
                    f"role {self.name!r}: the end of its membership in {parent!r} must "
                    "have a time zone"
                )
        hashed = self.hashed_password
        if hashed is not None and not hashed.startswith(PostgresConstants.SCRAM_PREFIX):
            raise ValueError(
                f"role {self.name!r}: hashed_password must be a SCRAM-SHA-256 hash"
            )

    def without_ended_memberships(self, now: datetime) -> Role:
        ended = {parent for parent, until in self.member_until.items() if until <= now}
        return replace(
            self,
            member_of=tuple(name for name in self.member_of if name not in ended),
            member_until={
                parent: until
                for parent, until in self.member_until.items()
                if parent not in ended
            },
        )

    def postgres_connection_limit(self) -> int:
        """The value for CONNECTION LIMIT, where -1 means no limit."""
        return postgres_connection_limit(
            unlimited=self.unlimited_connections, limit=self.connection_limit
        )

    def attribute_options(self) -> dict[RoleAttribute, sql.Composable]:
        """Each role attribute as the option that sets it in CREATE ROLE and ALTER
        ROLE. The password is left out when the role has none."""

        def flag(on: bool, word: LiteralString) -> sql.SQL:
            return sql.SQL(word if on else f"NO{word}")

        # Passed as text: VALID UNTIL only accepts a plain string constant, and
        # 'infinity' is how PostgreSQL writes "never".
        valid_until = (
            self.valid_until.isoformat() if self.valid_until is not None else "infinity"
        )
        options: dict[RoleAttribute, sql.Composable] = {
            RoleAttribute.SUPERUSER: flag(on=self.superuser, word="SUPERUSER"),
            RoleAttribute.INHERIT: flag(on=self.inherit, word="INHERIT"),
            RoleAttribute.CREATE_ROLE: flag(on=self.create_role, word="CREATEROLE"),
            RoleAttribute.CREATE_CATALOG: flag(on=self.create_catalog, word="CREATEDB"),
            RoleAttribute.LOGIN: flag(on=self.login, word="LOGIN"),
            RoleAttribute.REPLICATION: flag(on=self.replication, word="REPLICATION"),
            RoleAttribute.BYPASS_RLS: flag(on=self.bypass_rls, word="BYPASSRLS"),
            RoleAttribute.CONNECTION_LIMIT: sql.SQL("CONNECTION LIMIT {}").format(
                connection_limit_sql(limit=self.postgres_connection_limit())
            ),
            RoleAttribute.VALID_UNTIL: sql.SQL("VALID UNTIL {}").format(
                sql.Literal(valid_until)
            ),
        }
        if self.hashed_password is not None:
            hashed = sql.Literal(self.hashed_password)
            options[RoleAttribute.HASHED_PASSWORD] = sql.SQL("PASSWORD {}").format(
                hashed
            )
        return options

    def alter_statement(self, attributes: Collection[RoleAttribute]) -> sql.Composed:
        """ALTER ROLE for these attributes only, for a role that already exists."""
        options = self.attribute_options()
        return sql.SQL("ALTER ROLE {} WITH {};").format(
            sql.Identifier(self.name),
            sql.SQL(" ").join(options[attribute] for attribute in attributes),
        )

    def create_statements(self) -> list[sql.Composed]:
        attributes = self.attribute_options()
        if self.valid_until is None:
            del attributes[RoleAttribute.VALID_UNTIL]
        options = list(attributes.values())
        if self.member_of:
            roles = sql.SQL(", ").join(sql.Identifier(r) for r in self.member_of)
            options.append(sql.SQL("IN ROLE {}").format(roles))

        identifier = sql.Identifier(self.name)
        statements = [
            sql.SQL("CREATE ROLE {} WITH {};").format(
                identifier, sql.SQL(" ").join(options)
            )
        ]
        statements += self.setting_statements(names=self.config)
        if self.comment is not None:
            statements.append(self.comment_statement())
        return statements

    def setting_statements(self, names: Collection[str]) -> list[sql.Composed]:
        """ALTER ROLE ... SET for the named settings of config, in its order."""
        statements: list[sql.Composed] = []
        for key, value in self.config.items():
            if key not in names:
                continue
            values = (value,) if isinstance(value, str) else value
            statements.append(
                sql.SQL("ALTER ROLE {} SET {} = {};").format(
                    sql.Identifier(self.name),
                    sql.Identifier(*key.split(".")),
                    sql.SQL(", ").join(sql.Literal(v) for v in values),
                )
            )
        return statements

    def comment_statement(self) -> sql.Composed:
        """COMMENT ON ROLE. Without a comment it removes the one the role has."""
        comment = sql.SQL("NULL") if self.comment is None else sql.Literal(self.comment)
        return sql.SQL("COMMENT ON ROLE {} IS {};").format(
            sql.Identifier(self.name), comment
        )

    def grant_membership_statements(self) -> list[sql.Composed]:
        """For a role that already exists; create_statements sets membership itself."""
        return [
            sql.SQL("GRANT {} TO {};").format(
                sql.Identifier(group), sql.Identifier(self.name)
            )
            for group in self.member_of
        ]

    def revoke_membership_statement(self, group: RoleName) -> sql.Composed:
        return sql.SQL("REVOKE {} FROM {};").format(
            sql.Identifier(group), sql.Identifier(self.name)
        )


def effective_roles(
    name: RoleName, roles: Mapping[RoleName, Role]
) -> frozenset[RoleName]:
    """The role itself and every role it is a member of, directly or through other roles.
    Its privileges are those of all of them added together."""
    found: set[RoleName] = set()
    pending = [name]
    while pending:
        current = pending.pop()
        if current not in found:
            found.add(current)
            if current in roles:
                pending += roles[current].member_of
    return frozenset(found)
