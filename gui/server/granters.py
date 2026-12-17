"""Who may decide the members of a role, without being an admin. It is only the app that
knows: PostgreSQL's ADMIN OPTION is not used, because a role that has it can always add
itself. The app's server checks each time, and then saves the role like any other change."""

from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import LiteralString
import psycopg
from psycopg import sql
from psycopg.rows import class_row
from gui.server.people import OwnRole
from gui.server.requests import Change, ChangeKind
from shared.platform import PlatformName
from shared.postgres.role import Role, RoleName, effective_roles


@dataclass(frozen=True)
class Granter:
    """Whoever the one role belongs to may add members to the other, and remove them."""

    cluster: str  # the store's name for the cluster that both roles are in
    granter: RoleName  # a role that can log in
    role: RoleName  # whose members they decide
    until: datetime


@dataclass(frozen=True)
class Granting:
    """What one person may decide, with the roles of one cluster as they are declared
    now."""

    admin: bool  # User.admin: may decide everything
    own: frozenset[RoleName]  # the roles in the cluster that are theirs
    granted: frozenset[RoleName]  # the roles whose members they decide
    roles: dict[RoleName, Role]

    def refusal(self, change: Change) -> str | None:
        """Why they may not decide the change. None = they may."""
        if self.admin:
            return None
        if change.kind is ChangeKind.CREATE or change.parent is None:
            return "only an admin can decide about a new role"
        if change.parent not in self.granted:
            return f"you are not a granter of {change.parent}"
        member = self.roles.get(change.role)
        if member is None:
            return f"role {change.role} does not exist yet"
        if change.kind is ChangeKind.LEAVE and change.role in self.own:
            return None
        # Many can be members of one that cannot log in.
        if not member.login:
            return f"only an admin can decide about {change.role}: it cannot log in"
        if change.kind is ChangeKind.JOIN and any(
            change.role in effective_roles(name=own, roles=self.roles)
            for own in self.own
        ):
            return "a granter cannot give themselves a role"
        return None


def granting(
    admin: bool,
    own: Collection[OwnRole],
    granters: Collection[Granter],
    cluster: str,
    roles: Collection[Role],
    now: datetime,
) -> Granting:
    by_name = {role.name: role for role in roles}
    theirs = frozenset(
        each.role for each in own if each.cluster == cluster and each.role in by_name
    )
    granted = frozenset(
        each.role
        for each in granters
        if each.cluster == cluster
        and each.granter in theirs
        and each.role in by_name
        and each.until > now
    )
    return Granting(admin=admin, own=theirs, granted=granted, roles=by_name)


_TABLE: LiteralString = """
-- gui.server.granters.Granter
CREATE TABLE IF NOT EXISTS {schema}.granter (
    platform text NOT NULL,
    cluster text NOT NULL,
    granter text NOT NULL,
    role text NOT NULL,
    until timestamptz NOT NULL,
    PRIMARY KEY (platform, cluster, role, granter)
);
"""


@dataclass(frozen=True)
class _GranterRow:
    """A row of granter, with the types that the columns have."""

    cluster: str
    granter: str
    role: str
    until: datetime


@dataclass(frozen=True)
class GranterTables:
    """Reads and writes the table. None of it commits."""

    connection: psycopg.Connection
    schema: str  # the schema that the table is in
    platform: PlatformName  # whose granters these are

    def create(self) -> None:
        self._run(query=_TABLE)

    def granters(self) -> tuple[Granter, ...]:
        with self.connection.cursor(row_factory=class_row(_GranterRow)) as cursor:
            cursor.execute(
                self._sql(
                    query="SELECT cluster, granter, role, until FROM {schema}.granter "
                    "WHERE platform = %s ORDER BY cluster, role, granter"
                ),
                (self.platform,),
            )
            return tuple(
                Granter(
                    cluster=row.cluster,
                    granter=RoleName(row.granter),
                    role=RoleName(row.role),
                    until=row.until,
                )
                for row in cursor
            )

    def replace(self, before: Collection[Granter], after: Collection[Granter]) -> None:
        for each in before:
            self._run(
                "DELETE FROM {schema}.granter WHERE platform = %s AND cluster = %s "
                "AND granter = %s AND role = %s",
                *(self.platform, each.cluster, each.granter, each.role),
            )
        for each in after:
            self._run(
                "INSERT INTO {schema}.granter (platform, cluster, granter, role, until) "
                "VALUES (%s, %s, %s, %s, %s)",
                *(self.platform, each.cluster, each.granter, each.role, each.until),
            )

    def forget(self, cluster: str, role: RoleName) -> None:
        """For a role that is deleted: a new one of the same name starts without."""
        self._run(
            "DELETE FROM {schema}.granter WHERE platform = %s AND cluster = %s "
            "AND %s IN (granter, role)",
            *(self.platform, cluster, role),
        )

    def _sql(self, query: LiteralString) -> sql.Composed:
        return sql.SQL(query).format(schema=sql.Identifier(self.schema))

    def _run(self, query: LiteralString, *values: object) -> None:
        self.connection.execute(self._sql(query=query), values or None)
