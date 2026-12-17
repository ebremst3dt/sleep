"""The audit log: every action that changes something through the GUI, and who did it.

Each kind of action has a class of its own here, so that an entry always says what its
kind has to say. What someone does in their cart is not recorded, because only they see
it: the request that it becomes is.
"""

from __future__ import annotations
from collections.abc import Collection
import csv
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta
from enum import StrEnum
import io
from typing import Literal, LiteralString
import psycopg
from psycopg import sql
from psycopg.rows import class_row
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter
from gui.server.granters import Granter
from gui.server.login import User
from gui.server.people import OwnRole, Person
from gui.server.requests import Change, ChangeKind, RoleRequest
from shared.platform import PlatformName
from shared.postgres.role import Role, RoleName


class AuditAction(StrEnum):
    """The kinds of action. Each has its class below."""

    FIRST_SIGN_IN = "user.first_sign_in"
    SIGN_IN = "user.sign_in"
    SIGN_OUT = "user.sign_out"
    ROLE_CREATE = "role.create"
    ROLE_CHANGE = "role.change"
    ROLE_DELETE = "role.delete"
    REQUEST_SUBMIT = "request.submit"
    REQUEST_APPROVE = "request.approve"
    REQUEST_REJECT = "request.reject"
    REQUEST_APPROVAL_FAILED = "request.approval_failed"
    REQUEST_WITHDRAW = "request.withdraw"
    PERSON_ROLES = "person.roles"
    ROLE_GRANTERS = "role.granters"
    ROLES_IMPORT = "roles.import"
    SNAPSHOT_TAKE = "snapshot.take"
    SNAPSHOT_DOWNLOAD = "snapshot.download"
    SNAPSHOT_RESTORE = "snapshot.restore"
    AUDIT_DOWNLOAD = "audit.download"


@dataclass(frozen=True)
class FirstSignedIn:
    """Someone logged in who never had before. Recorded instead of SignedIn."""

    session: str  # Login.session
    action: Literal[AuditAction.FIRST_SIGN_IN] = AuditAction.FIRST_SIGN_IN

    @property
    def what(self) -> str:
        return ""

    @property
    def details(self) -> list[str]:
        return []

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class SignedIn:
    """Someone logged in again. Once for each login, and not each time the page is
    opened."""

    session: str  # Login.session
    action: Literal[AuditAction.SIGN_IN] = AuditAction.SIGN_IN

    @property
    def what(self) -> str:
        return ""

    @property
    def details(self) -> list[str]:
        return []

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class SignedOut:
    """Someone logged out, or the app did it for them. Not when they only closed the
    page."""

    session: str  # Login.session
    # How long nothing had been done, when that is why. None = they chose to log out.
    idle_minutes: int | None
    action: Literal[AuditAction.SIGN_OUT] = AuditAction.SIGN_OUT

    @property
    def what(self) -> str:
        return ""

    @property
    def details(self) -> list[str]:
        if self.idle_minutes is None:
            return []
        return [f"after {self.idle_minutes} min without activity"]

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class RoleCreated:
    """An admin declared a new role, without a request."""

    role: Role
    action: Literal[AuditAction.ROLE_CREATE] = AuditAction.ROLE_CREATE

    @property
    def what(self) -> str:
        return self.role.name

    @property
    def details(self) -> list[str]:
        return differences(before=Role(name=self.role.name), after=self.role)

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class RoleChanged:
    """An admin saved another declaration of a role, without a request. Or an admin or a
    granter added it to another role, or removed it."""

    before: Role
    after: Role
    action: Literal[AuditAction.ROLE_CHANGE] = AuditAction.ROLE_CHANGE

    @property
    def what(self) -> str:
        return self.after.name

    @property
    def details(self) -> list[str]:
        return differences(before=self.before, after=self.after)

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class RoleDeleted:
    """An admin took a role out of the declaration."""

    role: Role  # as it was
    members: tuple[RoleName, ...]  # who lost what they got through it
    action: Literal[AuditAction.ROLE_DELETE] = AuditAction.ROLE_DELETE

    @property
    def what(self) -> str:
        return self.role.name

    @property
    def details(self) -> list[str]:
        return [
            *(f"was a member of {parent}" for parent in self.role.member_of),
            *(f"{member} was a member of it" for member in self.members),
        ]

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class RequestSubmitted:
    """Someone asked for changes."""

    request: RoleRequest
    action: Literal[AuditAction.REQUEST_SUBMIT] = AuditAction.REQUEST_SUBMIT

    @property
    def what(self) -> str:
        return _request(request=self.request)

    @property
    def details(self) -> list[str]:
        return [_change(change=change) for change in self.request.changes]

    @property
    def note(self) -> str | None:
        return self.request.motivation


@dataclass(frozen=True)
class RequestApproved:
    """An admin or a granter approved changes of a request, and they were saved."""

    request: RoleRequest  # with only the changes that were approved
    note: str | None  # what the admin wrote
    action: Literal[AuditAction.REQUEST_APPROVE] = AuditAction.REQUEST_APPROVE

    @property
    def what(self) -> str:
        return f"{_request(request=self.request)}, by {self.request.person_name}"

    @property
    def details(self) -> list[str]:
        return [_change(change=change) for change in self.request.changes]


@dataclass(frozen=True)
class RequestRejected:
    """An admin or a granter rejected changes of a request."""

    request: RoleRequest  # with only the changes that were rejected
    note: str | None  # what the admin wrote
    action: Literal[AuditAction.REQUEST_REJECT] = AuditAction.REQUEST_REJECT

    @property
    def what(self) -> str:
        return f"{_request(request=self.request)}, by {self.request.person_name}"

    @property
    def details(self) -> list[str]:
        return [_change(change=change) for change in self.request.changes]


@dataclass(frozen=True)
class ApprovalFailed:
    """An admin or a granter approved changes of a request, and they could not be
    saved."""

    request: RoleRequest  # with only the changes that were to be approved
    note: str  # why not
    action: Literal[AuditAction.REQUEST_APPROVAL_FAILED] = (
        AuditAction.REQUEST_APPROVAL_FAILED
    )

    @property
    def what(self) -> str:
        return f"{_request(request=self.request)}, by {self.request.person_name}"

    @property
    def details(self) -> list[str]:
        return [_change(change=change) for change in self.request.changes]


@dataclass(frozen=True)
class RequestWithdrawn:
    """Whoever asked took back what was not decided yet."""

    request: RoleRequest  # with only the changes that were taken back
    to_cart: bool  # they were put in the cart again
    action: Literal[AuditAction.REQUEST_WITHDRAW] = AuditAction.REQUEST_WITHDRAW

    @property
    def what(self) -> str:
        where = ", back to the cart" if self.to_cart else ""
        return f"{_request(request=self.request)}{where}"

    @property
    def details(self) -> list[str]:
        return [_change(change=change) for change in self.request.changes]

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class PersonTied:
    """An admin changed which roles are a person's."""

    before: Person
    roles: tuple[OwnRole, ...]  # what they are after it
    action: Literal[AuditAction.PERSON_ROLES] = AuditAction.PERSON_ROLES

    @property
    def what(self) -> str:
        return self.before.name

    @property
    def details(self) -> list[str]:
        before, after = self.before.roles, self.roles
        return [
            *(f"no longer has {own.role}" for own in before if own not in after),
            *(f"has {own.role}" for own in after if own not in before),
        ]

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class GrantersChanged:
    """An admin changed who decides the members of a role."""

    role: RoleName
    before: tuple[Granter, ...]
    after: tuple[Granter, ...]
    action: Literal[AuditAction.ROLE_GRANTERS] = AuditAction.ROLE_GRANTERS

    @property
    def what(self) -> str:
        return self.role

    @property
    def details(self) -> list[str]:
        return granter_differences(before=self.before, after=self.after)

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class SnapshotTaken:
    """An admin took a snapshot. The one that the app takes each hour is not
    recorded."""

    action: Literal[AuditAction.SNAPSHOT_TAKE] = AuditAction.SNAPSHOT_TAKE

    @property
    def what(self) -> str:
        return "snapshot"

    @property
    def details(self) -> list[str]:
        return []

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class SnapshotDownloaded:
    """An admin opened or downloaded a snapshot, or what is declared now."""

    source: str  # which one
    action: Literal[AuditAction.SNAPSHOT_DOWNLOAD] = AuditAction.SNAPSHOT_DOWNLOAD

    @property
    def what(self) -> str:
        return self.source

    @property
    def details(self) -> list[str]:
        return []

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class SnapshotRestored:
    """An admin restored a snapshot. One for each cluster, and one for the people. The
    roles that it deleted each have a RoleDeleted."""

    source: str  # which one
    changes: tuple[str, ...]  # one for each role or person, and what changed
    action: Literal[AuditAction.SNAPSHOT_RESTORE] = AuditAction.SNAPSHOT_RESTORE

    @property
    def what(self) -> str:
        return self.source

    @property
    def details(self) -> list[str]:
        return [*self.changes]

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class RolesImported:
    """An admin imported roles from a text. One for each cluster, and one for the
    people."""

    changes: tuple[str, ...]  # one for each role or person, and what changed
    action: Literal[AuditAction.ROLES_IMPORT] = AuditAction.ROLES_IMPORT

    @property
    def what(self) -> str:
        return "roles"

    @property
    def details(self) -> list[str]:
        return [*self.changes]

    @property
    def note(self) -> str | None:
        return None


@dataclass(frozen=True)
class AuditFilter:
    """Which entries to show. None = whatever it is."""

    action: AuditAction | None = None
    since: datetime | None = None
    before: datetime | None = None
    # Found in who, what, the details or the note, in upper or lower case.
    text: str | None = None


@dataclass(frozen=True)
class AuditDownloaded:
    """Someone downloaded entries as a file."""

    chosen: AuditFilter
    entries: int  # how many were in the file
    action: Literal[AuditAction.AUDIT_DOWNLOAD] = AuditAction.AUDIT_DOWNLOAD

    @property
    def what(self) -> str:
        return f"{self.entries} {'entry' if self.entries == 1 else 'entries'}"

    @property
    def details(self) -> list[str]:
        chosen = self.chosen
        return [
            *([f"only {chosen.action}"] if chosen.action else []),
            *([f"from {_moment(moment=chosen.since)}"] if chosen.since else []),
            *([f"before {_moment(moment=chosen.before)}"] if chosen.before else []),
            *([f"only with {chosen.text!r}"] if chosen.text else []),
        ]

    @property
    def note(self) -> str | None:
        return None


type AuditEvent = (
    FirstSignedIn
    | SignedIn
    | SignedOut
    | RoleCreated
    | RoleChanged
    | RoleDeleted
    | RequestSubmitted
    | RequestApproved
    | RequestRejected
    | ApprovalFailed
    | RequestWithdrawn
    | PersonTied
    | GrantersChanged
    | SnapshotTaken
    | SnapshotDownloaded
    | SnapshotRestored
    | RolesImported
    | AuditDownloaded
)
_EVENT: TypeAdapter[AuditEvent] = TypeAdapter(AuditEvent)


@dataclass(frozen=True)
class AuditEntry:
    """An event as it is shown and downloaded. Its texts were written when it
    happened."""

    id: int
    at: datetime
    person_id: str  # the User who did it
    person_name: str
    # The store's name for it, or for each with a comma in between, when a request is
    # about several. None = it is not about a cluster.
    cluster: str | None
    action: AuditAction
    what: str  # the role or the request
    details: list[str]  # one line for each thing that was different
    note: str | None
    # False = rolekeeper did not answer, so it is not known whether the roles were saved.
    answered: bool


@dataclass(frozen=True)
class AuditPage:
    """The latest entries."""

    entries: list[AuditEntry]
    more: bool  # whether there are older ones


_TABLE: LiteralString = """
-- gui.server.audit.AuditEntry. Rows are only ever added.
CREATE TABLE IF NOT EXISTS {schema}.audit_entry (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    platform text NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    person_id text NOT NULL,
    person_name text NOT NULL,
    cluster text,
    action text NOT NULL,
    what text NOT NULL,
    details text[] NOT NULL,
    note text,
    answered boolean NOT NULL,
    -- The whole event: one of the classes in gui.server.audit.
    event jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_entry_latest
    ON {schema}.audit_entry (platform, id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS one_sign_in
    ON {schema}.audit_entry (platform, (event ->> 'session'))
    WHERE action IN ('user.first_sign_in', 'user.sign_in');
CREATE UNIQUE INDEX IF NOT EXISTS one_sign_out
    ON {schema}.audit_entry (platform, (event ->> 'session'))
    WHERE action = 'user.sign_out';
"""


@dataclass(frozen=True)
class AuditLog:
    """Reads the table and adds to it. Does not commit, so an entry is there only if
    what it is about is."""

    connection: psycopg.Connection
    schema: str  # the schema that the table is in
    platform: PlatformName  # whose entries these are

    def create(self) -> None:
        self.connection.execute(self._sql(query=_TABLE))

    def record(
        self, user: User, cluster: str | None, event: AuditEvent, answered: bool = True
    ) -> bool:
        """A login or logout that is already recorded is not recorded again. Returns
        whether it was recorded."""
        done = self.connection.execute(
            self._sql(
                query="""
                INSERT INTO {schema}.audit_entry (
                    platform, person_id, person_name, cluster, action, what, details,
                    note, answered, event
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                """
            ),
            (
                self.platform,
                user.id,
                user.name,
                cluster,
                event.action,
                event.what,
                event.details,
                event.note,
                answered,
                Jsonb(_EVENT.dump_python(event, mode="json")),
            ),
        )
        return done.rowcount == 1

    def entries(self, chosen: AuditFilter, limit: int | None) -> list[AuditEntry]:
        """The latest first."""
        with self.connection.cursor(row_factory=class_row(_AuditRow)) as cursor:
            cursor.execute(
                self._sql(
                    query="""
                    SELECT id, at, person_id, person_name, cluster, action, what,
                        details, note, answered
                    FROM {schema}.audit_entry
                    WHERE platform = %(platform)s
                        AND (%(action)s::text IS NULL OR action = %(action)s)
                        AND (%(since)s::timestamptz IS NULL OR at >= %(since)s)
                        AND (%(before)s::timestamptz IS NULL OR at < %(before)s)
                        AND strpos(
                            lower(concat_ws(
                                ' ', person_name, person_id, cluster, action, what,
                                array_to_string(details, ' '), note
                            )),
                            lower(%(text)s)
                        ) > 0
                    ORDER BY id DESC
                    LIMIT %(limit)s
                    """
                ),
                {
                    "platform": self.platform,
                    "action": chosen.action,
                    "since": chosen.since,
                    "before": chosen.before,
                    "text": (chosen.text or "").strip(),
                    "limit": limit,
                },
            )
            return [row.entry() for row in cursor]

    def _sql(self, query: LiteralString) -> sql.Composed:
        return sql.SQL(query).format(schema=sql.Identifier(self.schema))


@dataclass(frozen=True)
class _AuditRow:
    """A row of audit_entry, with the types that the columns have."""

    id: int
    at: datetime
    person_id: str
    person_name: str
    cluster: str | None
    action: str
    what: str
    details: list[str]
    note: str | None
    answered: bool

    def entry(self) -> AuditEntry:
        return AuditEntry(
            id=self.id,
            at=self.at,
            person_id=self.person_id,
            person_name=self.person_name,
            cluster=self.cluster,
            action=AuditAction(value=self.action),
            what=self.what,
            details=self.details,
            note=self.note,
            answered=self.answered,
        )


def as_csv(entries: Collection[AuditEntry]) -> bytes:
    """With semicolons and a byte order mark, which a Swedish Excel needs to open it
    right."""
    text = io.StringIO()
    sheet = csv.writer(text, delimiter=";")
    sheet.writerow(
        (
            *("when", "who", "id", "cluster", "action"),
            *("what", "details", "note", "confirmed"),
        )
    )
    for entry in entries:
        cells = (
            entry.at.astimezone().isoformat(timespec="seconds"),
            entry.person_name,
            entry.person_id,
            entry.cluster or "",
            entry.action.value,
            entry.what,
            "\n".join(entry.details),
            entry.note or "",
            "yes" if entry.answered else "no",
        )
        sheet.writerow([_not_a_formula(cell=cell) for cell in cells])
    return ("﻿" + text.getvalue()).encode()


def _not_a_formula(cell: str) -> str:
    """Excel runs a cell that starts like a formula, and people write some of them."""
    return f"'{cell}" if cell.startswith(("=", "+", "-", "@", "\t", "\r")) else cell


def differences(before: Role, after: Role) -> list[str]:
    """What saving after in place of before changes, one line for each thing."""
    found: list[str] = []
    for parent in before.member_of:
        if parent not in after.member_of:
            found.append(f"loses {parent}")
    for parent in after.member_of:
        until = after.member_until.get(parent)
        if parent not in before.member_of:
            found.append(f"gets {parent}{_until(until=until)}")
        elif until != before.member_until.get(parent):
            found.append(f"keeps {parent}{_until(until=until)}")
    plain = replace(after, member_of=before.member_of, member_until=before.member_until)
    for field in fields(Role):
        was, now = getattr(before, field.name), getattr(plain, field.name)
        # unlimited_connections says the same as connection_limit, and a hash is secret.
        if was != now and field.name not in (
            "unlimited_connections",
            "hashed_password",
        ):
            found.append(f"{field.name}: {_value(value=was)} → {_value(value=now)}")
    return found


def granter_differences(
    before: Collection[Granter], after: Collection[Granter]
) -> list[str]:
    still = {(each.cluster, each.granter, each.role) for each in after}
    return [
        *(
            f"{each.granter} is no longer a granter of {each.role}"
            for each in before
            if (each.cluster, each.granter, each.role) not in still
        ),
        *(
            f"{each.granter} is a granter of {each.role}{_until(until=each.until)}"
            for each in after
            if each not in before
        ),
    ]


def _value(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, datetime):
        return _moment(moment=value)
    return "nothing" if value is None else str(value)


def _moment(moment: datetime) -> str:
    return moment.astimezone().isoformat(sep=" ", timespec="minutes")


def _until(until: datetime | None) -> str:
    """The last day, like the GUI shows it: the end is when that day is over."""
    if until is None:
        return ""
    return f" until {(until - timedelta(seconds=1)).astimezone().date()}"


def _request(request: RoleRequest) -> str:
    return f"request {request.id}, {request.title}"


def _change(change: Change) -> str:
    if change.kind is ChangeKind.CREATE:
        kind = "can" if change.login else "cannot"
        catalogs = ", and can create catalogs" if change.create_catalog else ""
        return f"new role {change.role}, which {kind} log in{catalogs}"
    if change.kind is ChangeKind.JOIN:
        return f"{change.role} gets {change.parent}{_until(until=change.until)}"
    return f"{change.role} loses {change.parent}"
