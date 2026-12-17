"""The GUI's own tables: carts and requests. A cart is a request that is not submitted
yet. Each person has one, for every cluster, and only they see it.

They are on the connection that the libpq environment variables name, such as PGHOST
and PGDATABASE. Nothing here changes a role: see gui.server.reviews.
"""

from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import LiteralString
import psycopg
from psycopg import sql
from psycopg.rows import class_row
from gui.server.login import User
from shared.platform import PlatformName
from shared.postgres.role import RoleName


class ChangeKind(StrEnum):
    """What a change does when it is approved."""

    CREATE = "create"  # CREATE ROLE
    JOIN = "join"  # GRANT role TO role, until a date
    LEAVE = "leave"  # REVOKE role FROM role


class ChangeStatus(StrEnum):
    """How far a change has come."""

    PENDING = "pending"  # in a cart, or waiting for a decision
    # Approved, and being sent to rolekeeper. One that stays here was interrupted: it can be
    # approved again, which does no harm if it had been saved.
    APPROVING = "approving"
    APPROVED = "approved"  # saved by rolekeeper
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"  # taken back by the one who asked


@dataclass(frozen=True)
class Change:
    """One thing that a request asks for. The fields after create_catalog are the
    server's to set: what a browser sends in them is not used."""

    kind: ChangeKind
    role: RoleName  # the role it is about
    # The role it joins or leaves. None for a new role.
    parent: RoleName | None = None
    until: datetime | None = None  # when the membership ends. Only for a join.
    login: bool | None = None  # Only for a new role.
    # CREATEDB / NOCREATEDB. Only for a new role, where None is NOCREATEDB.
    create_catalog: bool | None = None
    cluster: str = ""  # the store's name for the cluster that the role is in
    id: int = 0
    status: ChangeStatus = ChangeStatus.PENDING
    # The name of the admin or the granter, or of whoever took it back.
    decided_by: str | None = None
    decided_at: datetime | None = None
    note: str | None = None  # what they wrote
    # Why it cannot be approved as it is. Not stored: see reviews.with_impossible.
    impossible: str | None = None
    # Whether the one who asks may decide it. Not stored: see gui.server.granters.
    decidable: bool = False


@dataclass(frozen=True)
class RoleRequest:
    """Changes to roles that someone asks for together. They can be in different
    clusters."""

    id: int
    person_id: str  # the User who asks
    person_name: str
    title: str
    motivation: str
    submitted_at: datetime
    changes: tuple[Change, ...]

    @property
    def clusters(self) -> tuple[str, ...]:
        return clusters_of(changes=self.changes)

    def within(self, clusters: Collection[str]) -> RoleRequest:
        """With only the changes in these clusters."""
        return replace(
            self,
            changes=tuple(each for each in self.changes if each.cluster in clusters),
        )


def clusters_of(changes: Collection[Change]) -> tuple[str, ...]:
    """Always in the same order, so that two who lock them do not wait for each other."""
    return tuple(sorted({change.cluster for change in changes}))


_TABLES: LiteralString = """
CREATE SCHEMA IF NOT EXISTS {schema};

-- gui.server.requests.RoleRequest
CREATE TABLE IF NOT EXISTS {schema}.request (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- The name of the platform that the clusters are part of, from rolekeeper.
    platform text NOT NULL,
    person_id text NOT NULL,
    person_name text NOT NULL,
    title text,
    motivation text,
    -- NULL = it is a cart.
    submitted_at timestamptz,
    CHECK (submitted_at IS NULL OR (title <> '' AND motivation <> ''))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_cart
    ON {schema}.request (platform, person_id) WHERE submitted_at IS NULL;

-- gui.server.requests.Change
CREATE TABLE IF NOT EXISTS {schema}.request_change (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request bigint NOT NULL REFERENCES {schema}.request ON DELETE CASCADE,
    cluster text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('create', 'join', 'leave')),
    role text NOT NULL,
    parent text,
    until timestamptz,
    login boolean,
    create_catalog boolean,
    status text NOT NULL DEFAULT 'pending'
        CONSTRAINT request_change_status_check CHECK (
            status IN ('pending', 'approving', 'approved', 'rejected', 'withdrawn')
        ),
    decided_by text,
    decided_at timestamptz,
    note text,
    UNIQUE NULLS NOT DISTINCT (request, cluster, role, parent),
    CHECK ((kind = 'create') = (parent IS NULL)),
    CHECK ((kind = 'create') = (login IS NOT NULL)),
    CHECK ((kind = 'join') = (until IS NOT NULL)),
    CHECK (create_catalog IS NULL OR kind = 'create')
);
-- For a table from before a request could be withdrawn.
ALTER TABLE {schema}.request_change
    DROP CONSTRAINT IF EXISTS request_change_status_check,
    ADD CONSTRAINT request_change_status_check CHECK (
        status IN ('pending', 'approving', 'approved', 'rejected', 'withdrawn')
    );
"""


@dataclass(frozen=True)
class _RequestRow:
    """A row of request, without its changes."""

    id: int
    person_id: str
    person_name: str
    title: str
    motivation: str
    submitted_at: datetime


@dataclass(frozen=True)
class _ChangeRow:
    """A row of request_change, with the types that the columns have."""

    request: int
    cluster: str
    kind: str
    role: str
    parent: str | None
    until: datetime | None
    login: bool | None
    create_catalog: bool | None
    id: int
    status: str
    decided_by: str | None
    decided_at: datetime | None
    note: str | None

    def change(self) -> Change:
        return Change(
            kind=ChangeKind(value=self.kind),
            role=RoleName(self.role),
            parent=None if self.parent is None else RoleName(self.parent),
            until=self.until,
            login=self.login,
            create_catalog=self.create_catalog,
            cluster=self.cluster,
            id=self.id,
            status=ChangeStatus(value=self.status),
            decided_by=self.decided_by,
            decided_at=self.decided_at,
            note=self.note,
        )


@dataclass(frozen=True)
class RequestTables:
    """Reads and writes the tables. None of it commits."""

    connection: psycopg.Connection
    schema: str  # the schema that the tables are in
    # Whose carts and requests these are: several platforms can share the tables, and
    # have a cluster of the same name.
    platform: PlatformName

    def create(self) -> None:
        # Two servers that start at the same time would both try to create them.
        self._run(query="SELECT pg_advisory_xact_lock(hashtext('pomegrant tables'))")
        self._run(query=_TABLES)

    def lock_roles(self, cluster: str) -> None:
        """Until the transaction ends, nobody else changes the cluster's roles through
        the GUI, so what is read can be changed and saved."""
        self._run(
            "SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
            f"pomegrant roles {self.platform}",
            cluster,
        )

    def cart(self, user: User) -> tuple[Change, ...]:
        return self._changes(
            "request IN (SELECT id FROM {schema}.request WHERE platform = %s "
            "AND person_id = %s AND submitted_at IS NULL)",
            self.platform,
            user.id,
        )

    def replace_in_cart(
        self, cluster: str, user: User, role: RoleName, changes: Collection[Change]
    ) -> None:
        """What the cart has about the role becomes these changes."""
        self._create_cart(user=user)
        self._run(
            """
            DELETE FROM {schema}.request_change AS change
            USING {schema}.request AS cart
            WHERE change.request = cart.id AND change.cluster = %s AND change.role = %s
                AND cart.platform = %s AND cart.person_id = %s
                AND cart.submitted_at IS NULL
            """,
            cluster,
            role,
            self.platform,
            user.id,
        )
        self._insert_in_cart(
            user=user,
            changes=[replace(each, cluster=cluster, role=role) for each in changes],
        )

    def add_to_cart(self, user: User, changes: Collection[Change]) -> None:
        """They replace what the cart has of the same memberships. The rest stays."""
        self._create_cart(user=user)
        for change in changes:
            self._run(
                """
                DELETE FROM {schema}.request_change AS change
                USING {schema}.request AS cart
                WHERE change.request = cart.id AND change.cluster = %s
                    AND change.role = %s AND change.parent IS NOT DISTINCT FROM %s
                    AND cart.platform = %s AND cart.person_id = %s
                    AND cart.submitted_at IS NULL
                """,
                change.cluster,
                change.role,
                change.parent,
                self.platform,
                user.id,
            )
        self._insert_in_cart(user=user, changes=changes)

    def _insert_in_cart(self, user: User, changes: Collection[Change]) -> None:
        for change in changes:
            self._run(
                """
                INSERT INTO {schema}.request_change (
                    request, cluster, kind, role, parent, until, login, create_catalog
                )
                SELECT id, %s, %s, %s, %s, %s, %s, %s FROM {schema}.request
                WHERE platform = %s AND person_id = %s AND submitted_at IS NULL
                """,
                change.cluster,
                change.kind,
                change.role,
                change.parent,
                change.until,
                change.login,
                change.create_catalog,
                self.platform,
                user.id,
            )

    def _create_cart(self, user: User) -> None:
        """Nothing, when they have one."""
        self._run(
            "INSERT INTO {schema}.request (platform, person_id, person_name) "
            "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            self.platform,
            user.id,
            user.name,
        )

    def copy_to_cart(self, user: User, change_ids: Collection[int]) -> None:
        """Where the cart has a change of the same membership already, that one stays."""
        self._create_cart(user=user)
        self._run(
            """
            INSERT INTO {schema}.request_change (
                request, cluster, kind, role, parent, until, login, create_catalog
            )
            SELECT cart.id, change.cluster, change.kind, change.role, change.parent,
                change.until, change.login, change.create_catalog
            FROM {schema}.request_change AS change, {schema}.request AS cart
            WHERE change.id = ANY(%s) AND cart.platform = %s AND cart.person_id = %s
                AND cart.submitted_at IS NULL
            ORDER BY change.id
            ON CONFLICT DO NOTHING
            """,
            list(change_ids),
            self.platform,
            user.id,
        )

    def remove_from_cart(self, user: User, change_id: int) -> None:
        """A new role takes the other changes that need it with it."""
        self._run(
            """
            DELETE FROM {schema}.request_change AS change
            USING {schema}.request_change AS removed, {schema}.request AS cart
            WHERE removed.id = %s AND removed.request = cart.id
                AND cart.platform = %s AND cart.person_id = %s
                AND cart.submitted_at IS NULL AND change.request = cart.id
                AND change.cluster = removed.cluster
                AND (
                    change.id = removed.id
                    OR removed.kind = 'create'
                    AND removed.role IN (change.role, change.parent)
                )
            """,
            change_id,
            self.platform,
            user.id,
        )

    def submit_cart(
        self, user: User, title: str, motivation: str
    ) -> RoleRequest | None:
        """None when there is no cart."""
        row = self.connection.execute(
            self._sql(
                query="UPDATE {schema}.request SET title = %s, motivation = %s, "
                "person_name = %s, submitted_at = now() "
                "WHERE platform = %s AND person_id = %s "
                "AND submitted_at IS NULL RETURNING id"
            ),
            (title, motivation, user.name, self.platform, user.id),
        ).fetchone()
        return None if row is None else self.lock_request(request_id=row[0])

    def requests(self) -> list[RoleRequest]:
        """Everyone's, the latest first."""
        rows = self._rows("platform = %s", self.platform)
        changes = self._changes_by_request(request_ids=[row.id for row in rows])
        return [self._request(row=row, changes=changes.get(row.id, ())) for row in rows]

    def lock_request(self, request_id: int) -> RoleRequest | None:
        """The request, which nobody else can decide until the transaction ends."""
        self._run("SELECT FROM {schema}.request WHERE id = %s FOR UPDATE", request_id)
        rows = self._rows("platform = %s AND id = %s", self.platform, request_id)
        if not rows:
            return None
        return self._request(
            row=rows[0], changes=self._changes("request = %s", request_id)
        )

    def decide(
        self,
        change_ids: Collection[int],
        status: ChangeStatus,
        user: User,
        note: str | None,
    ) -> None:
        self._run(
            "UPDATE {schema}.request_change SET status = %s, decided_by = %s, "
            "decided_at = now(), note = %s WHERE id = ANY(%s)",
            status,
            user.name,
            note,
            list(change_ids),
        )

    def undo_decision(self, change_ids: Collection[int]) -> None:
        self._run(
            "UPDATE {schema}.request_change SET status = 'pending', decided_by = NULL, "
            "decided_at = NULL, note = NULL WHERE id = ANY(%s)",
            list(change_ids),
        )

    def _rows(self, where: LiteralString, *values: object) -> list[_RequestRow]:
        with self.connection.cursor(row_factory=class_row(_RequestRow)) as cursor:
            cursor.execute(
                self._sql(
                    query="SELECT id, person_id, person_name, title, motivation, "
                    "submitted_at FROM {schema}.request "
                    "WHERE submitted_at IS NOT NULL AND "
                    + where
                    + " ORDER BY submitted_at DESC, id DESC"
                ),
                values,
            )
            return cursor.fetchall()

    def _changes(self, where: LiteralString, *values: object) -> tuple[Change, ...]:
        rows = self._change_rows(where, *values)
        return tuple(row.change() for row in rows)

    def _changes_by_request(
        self, request_ids: list[int]
    ) -> dict[int, tuple[Change, ...]]:
        found: dict[int, tuple[Change, ...]] = {}
        for row in self._change_rows("request = ANY(%s)", request_ids):
            found[row.request] = (*found.get(row.request, ()), row.change())
        return found

    def _change_rows(self, where: LiteralString, *values: object) -> list[_ChangeRow]:
        with self.connection.cursor(row_factory=class_row(_ChangeRow)) as cursor:
            cursor.execute(
                self._sql(
                    query="SELECT request, cluster, kind, role, parent, until, login, "
                    "create_catalog, id, status, decided_by, decided_at, note "
                    "FROM {schema}.request_change WHERE " + where + " ORDER BY id"
                ),
                values,
            )
            return cursor.fetchall()

    @staticmethod
    def _request(row: _RequestRow, changes: tuple[Change, ...]) -> RoleRequest:
        return RoleRequest(
            id=row.id,
            person_id=row.person_id,
            person_name=row.person_name,
            title=row.title,
            motivation=row.motivation,
            submitted_at=row.submitted_at,
            changes=changes,
        )

    def _sql(self, query: LiteralString) -> sql.Composed:
        return sql.SQL(query).format(schema=sql.Identifier(self.schema))

    def _run(self, query: LiteralString, *values: object) -> None:
        self.connection.execute(self._sql(query=query), values or None)
