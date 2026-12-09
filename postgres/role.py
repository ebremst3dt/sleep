from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import LiteralString
from psycopg import sql
from columns import column
from postgres.constants import PostgresConstants
from validation import PositiveInt, postgres_connection_limit


# This library's own rule, stricter than PostgreSQL, which accepts anything inside
# double quotes.
_ALLOWED = re.compile(r"[a-z][a-z0-9_]*")


class RoleName(str):
    """rolname in pg_roles: the identifier a role is created and granted to by.

    A plain str is not accepted where a RoleName is expected, so a role name is
    always built on purpose and checked here once. Only lowercase letters, digits
    and underscores are allowed, starting with a letter: stricter than PostgreSQL,
    which accepts anything inside double quotes.
    """

    __slots__ = ()

    def __new__(cls, name: str) -> RoleName:
        if not _ALLOWED.fullmatch(name):
            raise ValueError(
                f"role name {name!r} must start with a lowercase letter and contain "
                "only lowercase letters, digits and underscores"
            )
        limit = PostgresConstants.MAX_IDENTIFIER_BYTES
        if len(name.encode()) > limit:
            raise ValueError(f"role name {name!r} is longer than {limit} bytes")
        if name == PostgresConstants.PUBLIC or name.startswith(
            PostgresConstants.RESERVED_ROLE_PREFIX
        ):
            raise ValueError(f"role name {name!r} is reserved by PostgreSQL")
        return super().__new__(cls, name)


@dataclass(frozen=True)
class Role:
    """CREATE ROLE: a user, a service account and a group are all roles.

    Defaults match what CREATE ROLE gives you when no options are specified.

    Field metadata names the matching column in pg_roles; see postgres_columns().
    """

    # The name after CREATE ROLE.
    name: RoleName = field(metadata=column("rolname"))
    # SUPERUSER / NOSUPERUSER: skips every permission check.
    superuser: bool = field(default=False, metadata=column("rolsuper"))
    # INHERIT / NOINHERIT: uses the privileges of the roles it is a member of
    # without having to SET ROLE to them.
    inherit: bool = field(default=True, metadata=column("rolinherit"))
    # CREATEROLE / NOCREATEROLE: may create roles and manage the ones it created.
    create_role: bool = field(default=False, metadata=column("rolcreaterole"))
    # CREATEDB / NOCREATEDB: may create catalogs.
    create_catalog: bool = field(default=False, metadata=column("rolcreatedb"))
    # LOGIN / NOLOGIN: may connect. Without it the role only serves as a group.
    # In a Cluster, the name of a role that can log in must say whether it is a human
    # or a service account; see role_names.RoleNames.
    login: bool = field(default=False, metadata=column("rolcanlogin"))
    # REPLICATION / NOREPLICATION: may start streaming replication.
    replication: bool = field(default=False, metadata=column("rolreplication"))
    # BYPASSRLS / NOBYPASSRLS: is not restricted by row-level security policies.
    bypass_rls: bool = field(default=False, metadata=column("rolbypassrls"))
    # CONNECTION LIMIT -1, which is how PostgreSQL writes "no limit".
    unlimited_connections: bool = True
    # CONNECTION LIMIT n: how many connections the role may have open at once.
    connection_limit: PositiveInt | None = field(
        default=None, metadata=column("rolconnlimit")
    )
    # PASSWORD '...'. A SCRAM-SHA-256 hash, never plain text; see
    # postgres.password.hash_password.
    hashed_password: str | None = field(
        default=None, repr=False, metadata=column("rolpassword")
    )
    # VALID UNTIL '...': the password stops working after this time.
    valid_until: datetime | None = field(default=None, metadata=column("rolvaliduntil"))
    # ALTER ROLE ... SET; use a tuple for list-valued settings like search_path.
    config: dict[str, str | tuple[str, ...]] = field(
        default_factory=dict, metadata=column("rolconfig")
    )
    # IN ROLE in CREATE ROLE, or GRANT role TO this role afterwards; stored in
    # pg_auth_members. The role gets everything these roles have.
    member_of: tuple[RoleName, ...] = ()
    # No PostgreSQL equivalent. Roles this role may decide the members of, without
    # getting their access itself: the application checks it and runs the change as
    # its own account. See Cluster.grant_membership_statement.
    admin_of: tuple[RoleName, ...] = ()
    comment: str | None = None  # COMMENT ON ROLE

    def __post_init__(self) -> None:
        postgres_connection_limit(self.unlimited_connections, self.connection_limit)
        for name in (self.name, *self.member_of, *self.admin_of):
            if not isinstance(name, RoleName):
                raise TypeError(f"role name {name!r} must be a RoleName, not a str")
        both = sorted(set(self.member_of) & set(self.admin_of))
        if both:
            raise ValueError(
                f"role {self.name!r} is both a member and an admin of: {', '.join(both)}"
            )
        hashed = self.hashed_password
        if hashed is not None and not hashed.startswith(PostgresConstants.SCRAM_PREFIX):
            raise ValueError(
                f"role {self.name!r}: hashed_password must be a SCRAM-SHA-256 hash"
            )

    def postgres_connection_limit(self) -> int:
        """The value for CONNECTION LIMIT, where -1 means no limit."""
        return postgres_connection_limit(
            self.unlimited_connections, self.connection_limit
        )

    def attribute_options(self) -> dict[str, sql.Composable]:
        """Each role attribute as the option that sets it in CREATE ROLE and ALTER
        ROLE, keyed by the field it comes from."""

        def flag(on: bool, word: LiteralString) -> sql.SQL:
            return sql.SQL(word if on else f"NO{word}")

        # Passed as text: VALID UNTIL only accepts a plain string constant, and
        # 'infinity' is how PostgreSQL writes "never".
        valid_until = (
            self.valid_until.isoformat() if self.valid_until is not None else "infinity"
        )
        options: dict[str, sql.Composable] = {
            "superuser": flag(self.superuser, "SUPERUSER"),
            "inherit": flag(self.inherit, "INHERIT"),
            "create_role": flag(self.create_role, "CREATEROLE"),
            "create_catalog": flag(self.create_catalog, "CREATEDB"),
            "login": flag(self.login, "LOGIN"),
            "replication": flag(self.replication, "REPLICATION"),
            "bypass_rls": flag(self.bypass_rls, "BYPASSRLS"),
            "connection_limit": sql.SQL("CONNECTION LIMIT {}").format(
                sql.Literal(self.postgres_connection_limit())
            ),
            "valid_until": sql.SQL("VALID UNTIL {}").format(sql.Literal(valid_until)),
        }
        if self.hashed_password is not None:
            hashed = sql.Literal(self.hashed_password)
            options["hashed_password"] = sql.SQL("PASSWORD {}").format(hashed)
        return options

    def alter_statement(self, fields: Collection[str]) -> sql.Composed:
        """ALTER ROLE for the named fields only, for a role that already exists."""
        options = self.attribute_options()
        return sql.SQL("ALTER ROLE {} WITH {};").format(
            sql.Identifier(self.name),
            sql.SQL(" ").join(options[name] for name in fields),
        )

    def create_statements(self) -> list[sql.Composed]:
        attributes = self.attribute_options()
        if self.valid_until is None:
            del attributes["valid_until"]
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
        for key, value in self.config.items():
            values = (value,) if isinstance(value, str) else value
            statements.append(
                sql.SQL("ALTER ROLE {} SET {} = {};").format(
                    identifier,
                    sql.Identifier(*key.split(".")),
                    sql.SQL(", ").join(sql.Literal(v) for v in values),
                )
            )
        if self.comment is not None:
            statements.append(
                sql.SQL("COMMENT ON ROLE {} IS {};").format(
                    identifier, sql.Literal(self.comment)
                )
            )
        return statements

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
