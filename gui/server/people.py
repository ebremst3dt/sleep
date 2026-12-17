"""The people who have logged in, and which roles are theirs. Being tied to a role gives
nobody any rights in a cluster. In the app it gives what the role is a granter of: see
gui.server.granters."""

from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import LiteralString
import psycopg
from psycopg import sql
from psycopg.rows import class_row
from gui.server.login import User
from shared.platform import PlatformName
from shared.postgres.role import RoleName


@dataclass(frozen=True)
class OwnRole:
    """A role that is tied to a person."""

    cluster: str  # the store's name for the cluster
    role: RoleName


@dataclass(frozen=True)
class Person:
    """Someone who has logged in, or whose id was imported."""

    id: str  # User.id: the HSA-ID, which is the same each time they log in
    # As it was in their latest login. Their id, until they have logged in.
    name: str
    first_login: datetime | None  # None = not yet
    # The same as the first until there is another.
    last_login: datetime | None
    # They can have several, in one cluster or in many. A role has at most one person.
    roles: tuple[OwnRole, ...]


_TABLES: LiteralString = """
-- gui.server.people.Person
CREATE TABLE IF NOT EXISTS {schema}.person (
    platform text NOT NULL,
    id text NOT NULL,
    name text NOT NULL,
    -- NULL = not yet
    first_login timestamptz,
    last_login timestamptz,
    PRIMARY KEY (platform, id)
);

-- gui.server.people.OwnRole
CREATE TABLE IF NOT EXISTS {schema}.person_role (
    platform text NOT NULL,
    person text NOT NULL,
    cluster text NOT NULL,
    role text NOT NULL,
    PRIMARY KEY (platform, cluster, role),
    FOREIGN KEY (platform, person) REFERENCES {schema}.person ON DELETE CASCADE
);
"""


@dataclass(frozen=True)
class _PersonRow:
    id: str
    name: str
    first_login: datetime | None
    last_login: datetime | None


@dataclass(frozen=True)
class _RoleRow:
    """A row of person_role, with the types that the columns have."""

    person: str
    cluster: str
    role: str


@dataclass(frozen=True)
class PeopleTables:
    """Reads and writes the tables. None of it commits."""

    connection: psycopg.Connection
    schema: str  # the schema that the tables are in
    platform: PlatformName  # whose people these are

    def create(self) -> None:
        self._run(query=_TABLES)

    def remember(self, user: User) -> None:
        """Saves that the person has logged in, with the name they have now."""
        self._run(
            "INSERT INTO {schema}.person AS person "
            "(platform, id, name, first_login, last_login) "
            "VALUES (%s, %s, %s, now(), now()) ON CONFLICT (platform, id) DO UPDATE "
            "SET name = excluded.name, last_login = excluded.last_login, "
            "first_login = coalesce(person.first_login, excluded.first_login)",
            self.platform,
            user.id,
            user.name,
        )

    def has_logged_in(self, user: User) -> bool:
        found = self.connection.execute(
            self._sql(
                query="SELECT FROM {schema}.person "
                "WHERE platform = %s AND id = %s AND first_login IS NOT NULL"
            ),
            (self.platform, user.id),
        )
        return found.rowcount == 1

    def people(self) -> list[Person]:
        with self.connection.cursor(row_factory=class_row(_PersonRow)) as cursor:
            cursor.execute(
                self._sql(
                    query="SELECT id, name, first_login, last_login "
                    "FROM {schema}.person WHERE platform = %s ORDER BY lower(name), id"
                ),
                (self.platform,),
            )
            rows = cursor.fetchall()
        with self.connection.cursor(row_factory=class_row(_RoleRow)) as cursor:
            cursor.execute(
                self._sql(
                    query="SELECT person, cluster, role FROM {schema}.person_role "
                    "WHERE platform = %s ORDER BY cluster, role"
                ),
                (self.platform,),
            )
            tied = cursor.fetchall()
        return [
            Person(
                id=row.id,
                name=row.name,
                first_login=row.first_login,
                last_login=row.last_login,
                roles=tuple(
                    OwnRole(cluster=each.cluster, role=RoleName(each.role))
                    for each in tied
                    if each.person == row.id
                ),
            )
            for row in rows
        ]

    def tie(self, person_id: str, roles: Collection[OwnRole]) -> None:
        """These become the person's roles. Raises UniqueViolation when one is another
        person's."""
        self._run(
            "DELETE FROM {schema}.person_role WHERE platform = %s AND person = %s",
            self.platform,
            person_id,
        )
        for own in roles:
            self._run(
                "INSERT INTO {schema}.person_role (platform, person, cluster, role) "
                "VALUES (%s, %s, %s, %s)",
                self.platform,
                person_id,
                own.cluster,
                own.role,
            )

    def add(self, person: Person) -> None:
        """Someone who was imported, if they are not saved already. Without roles."""
        self._run(
            "INSERT INTO {schema}.person (platform, id, name) "
            "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            self.platform,
            person.id,
            person.name,
        )

    def forget_unused(self) -> None:
        """Whoever has not logged in is only here for the roles that are theirs."""
        self._run(
            "DELETE FROM {schema}.person AS person "
            "WHERE platform = %s AND first_login IS NULL AND NOT EXISTS ("
            "SELECT FROM {schema}.person_role AS own "
            "WHERE own.platform = person.platform AND own.person = person.id)",
            self.platform,
        )

    def untie(self, own: OwnRole) -> None:
        """For a role that is deleted: a new one of the same name is not theirs."""
        self._run(
            "DELETE FROM {schema}.person_role "
            "WHERE platform = %s AND cluster = %s AND role = %s",
            self.platform,
            own.cluster,
            own.role,
        )

    def _sql(self, query: LiteralString) -> sql.Composed:
        return sql.SQL(query).format(schema=sql.Identifier(self.schema))

    def _run(self, query: LiteralString, *values: object) -> None:
        self.connection.execute(self._sql(query=query), values or None)
