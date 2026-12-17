"""Snapshots: everything that Pome notation can say, as it was at one time. See
gui.server.pome_notation.

Not in a snapshot: passwords, because rolekeeper never gives them out; schemas, catalogs and what
is granted on them, because the app does not edit them; and requests and the audit, which
say what has happened."""

from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from typing import LiteralString
import psycopg
from psycopg import sql
from psycopg.rows import class_row
from storing.declaration import PlatformName


@dataclass(frozen=True)
class SnapshotSettings:
    """How often a snapshot is taken, when something has changed, and how long they are
    kept. One that is too old or too many is deleted, but never the latest.
    gui.server.settings reads them from the environment variables."""

    hours: int  # between two of them. POME_SNAPSHOT_HOURS, or 1.
    days: int  # how old one gets. POME_SNAPSHOT_DAYS, or 30.
    most: int  # how many there can be. POME_SNAPSHOT_MOST, or 168.

    def __post_init__(self) -> None:
        for name, value, highest in (
            ("hours", self.hours, 168),
            ("days", self.days, 3650),
            ("most", self.most, 10000),
        ):
            if not 1 <= value <= highest:
                raise ValueError(
                    f"snapshots: {name} must be from 1 to {highest}, not {value}"
                )


@dataclass(frozen=True)
class Snapshot:
    id: int
    taken_at: datetime
    note: str | None  # why it was taken. None = it was time for one.
    bytes: int  # how long its text is
    current: bool  # it is what is declared now


_TABLES: LiteralString = """
-- gui.server.snapshots.Snapshot
CREATE TABLE IF NOT EXISTS {schema}.snapshot (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    platform text NOT NULL,
    taken_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    note text,
    -- In Pome notation.
    content text NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshot_latest ON {schema}.snapshot (platform, id DESC);
"""


@dataclass(frozen=True)
class SnapshotTables:
    """Reads and writes the tables. None of it commits."""

    connection: psycopg.Connection
    schema: str  # the schema that the tables are in
    platform: PlatformName  # whose snapshots these are
    settings: SnapshotSettings

    def create(self) -> None:
        self._run(query=_TABLES)

    def take(self, content: str, note: str | None, always: bool) -> bool:
        """Without always, only if something has changed since the latest one. Returns
        whether it was taken."""
        # Two servers would both take the one that it is time for.
        self._run(
            "SELECT pg_advisory_xact_lock(hashtext('pomegrant snapshots'), hashtext(%s))",
            self.platform,
        )
        latest = self.connection.execute(
            self._sql(
                query="SELECT content FROM {schema}.snapshot WHERE platform = %s "
                "ORDER BY id DESC LIMIT 1"
            ),
            (self.platform,),
        ).fetchone()
        wanted = always or latest is None or latest[0] != content
        if wanted:
            self._run(
                "INSERT INTO {schema}.snapshot (platform, note, content) "
                "VALUES (%s, %s, %s)",
                self.platform,
                note,
                content,
            )
        self._delete_old()
        return wanted

    def _delete_old(self) -> None:
        self._run(
            """
            DELETE FROM {schema}.snapshot USING (
                SELECT id, row_number() OVER (ORDER BY id DESC) AS place
                FROM {schema}.snapshot WHERE platform = %s
            ) AS placed
            WHERE snapshot.id = placed.id AND place > 1
                AND (place > %s OR taken_at < now() - make_interval(days => %s))
            """,
            self.platform,
            self.settings.most,
            self.settings.days,
        )

    def snapshots(self, content_now: str) -> list[Snapshot]:
        """The latest first."""
        with self.connection.cursor(row_factory=class_row(Snapshot)) as cursor:
            cursor.execute(
                self._sql(
                    query="SELECT id, taken_at, note, octet_length(content) AS bytes, "
                    "content = %s AS current FROM {schema}.snapshot "
                    "WHERE platform = %s ORDER BY id DESC"
                ),
                (content_now, self.platform),
            )
            return cursor.fetchall()

    def content(self, snapshot_id: int) -> str | None:
        row = self.connection.execute(
            self._sql(
                query="SELECT content FROM {schema}.snapshot WHERE platform = %s AND id = %s"
            ),
            (self.platform, snapshot_id),
        ).fetchone()
        return None if row is None else row[0]

    def _sql(self, query: LiteralString) -> sql.Composed:
        return sql.SQL(query).format(schema=sql.Identifier(self.schema))

    def _run(self, query: LiteralString, *values: object) -> None:
        self.connection.execute(self._sql(query=query), values or None)
