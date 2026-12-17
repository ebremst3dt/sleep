"""Writes what is declared as a text. What it looks like is in docs/pome-notation.md."""

from __future__ import annotations
from collections.abc import Collection
from datetime import UTC, date, datetime, time, timedelta
import re
from zoneinfo import ZoneInfo
from gui.server.pome_notation.access import (
    CREATE,
    READ,
    WRITE,
    access_roles,
    plain_access_role,
)
from gui.server.pome_notation.parse import end_date_problem, read_end_date
from gui.server.pome_notation.platform import PomePlatform
from shared.postgres.role import Role, RoleName
from shared.role_names import RoleNameConfig, RoleNames

_KEY = """\
# --cluster  the roles after it are in this cluster
# --role     a role     --id  whose it is     -L  most connections at once
#            --password-exp  last day its password works     --comment  "text"
# -p         its parent role
# -r  -rw    read, or read and write, in a schema
# -c         create schemas in a catalog     -c *  create catalogs
# -g         whose it is can add people to the role, and remove them
# :date      after the name in -p, -r, -rw, -c or -g: its last day
# Whole words work too: --parent, --read, --read-write, --create, --granter and
# --connection-limit for -p, -r, -rw, -c, -g and -L
"""


def write_pome(now: PomePlatform, config: RoleNameConfig, zone: ZoneInfo) -> str:
    """The same for the same content, so that two texts can be compared."""
    owners = {
        (own.cluster, own.role): person.id
        for person in now.people
        for own in person.roles
    }
    blocks = [f"# Pome notation, platform {now.name}\n#\n{_KEY}"]
    for declared in now.clusters:
        cluster_names = RoleNames(config=config, cluster=declared.cluster)
        access = access_roles(roles=declared.roles)
        lines = [f"--cluster {declared.cluster}"]
        for role in sorted(
            declared.roles, key=lambda each: _place(role=each, names=cluster_names)
        ):
            if role.name in access and role == plain_access_role(role=role):
                continue  # they come with the schema or the catalog
            owner = owners.get((declared.cluster, role.name))
            lines += _role_lines(
                role=role,
                owner=owner,
                access=access,
                prefix=cluster_names.prefix,
                zone=zone,
            )
            for each in sorted(now.granters, key=lambda each: each.role):
                if (each.cluster, each.granter) == (declared.cluster, role.name):
                    short = each.role.removeprefix(cluster_names.prefix)
                    lines.append(
                        f"  -g {short}{_colon_end(until=each.until, zone=zone)}"
                    )
        blocks.append("\n".join(lines) + "\n")
    return "\n".join(blocks)


def _place(role: Role, names: RoleNames) -> tuple[int, str]:
    """Teams first, then people and then programs."""
    if not role.login:
        return 0, role.name
    is_human = role.name.startswith(f"{names.prefix}{names.config.human_slug}")
    return (1 if is_human else 2), role.name


def _role_lines(
    role: Role,
    owner: str | None,
    access: Collection[RoleName],
    prefix: str,
    zone: ZoneInfo,
) -> list[str]:
    head = f"--role {role.name.removeprefix(prefix)}"
    if owner is not None:
        head += f" --id {_value(text=owner)}"
    if role.connection_limit is not None:
        head += f" -L {role.connection_limit}"
    if role.valid_until is not None:
        head += f" --password-exp {_write_end_date(end=role.valid_until, zone=zone)}"
    if role.comment is not None:
        head += f" --comment {_quoted(text=role.comment)}"
    teams: list[str] = []
    accesses: list[str] = []
    for parent in sorted(role.member_of):
        end = _colon_end(until=role.member_until.get(parent), zone=zone)
        short = parent.removeprefix(prefix)
        if parent not in access:
            teams.append(f"  -p {short}{end}")
        elif parent.endswith(CREATE):
            accesses.append(f"  -c {short.removesuffix(CREATE)}{end}")
        elif parent.endswith(WRITE):
            accesses.append(f"  -rw {short.removesuffix(WRITE)}{end}")
        else:
            accesses.append(f"  -r {short.removesuffix(READ)}{end}")
    catalogs = ["  -c *"] if role.create_catalog else []
    return [head, *teams, *accesses, *catalogs]


def _colon_end(until: datetime | None, zone: ZoneInfo) -> str:
    return f":{_write_end_date(end=until, zone=zone)}" if until else ""


def _write_end_date(end: datetime, zone: ZoneInfo) -> str:
    """The last day, when the end is at midnight, and otherwise the time too."""
    in_utc = end.astimezone(UTC)
    # In the zone, the first and the last day there are could be in a year there is not.
    if date.min < in_utc.date() < date.max:
        local = end.astimezone(zone)
        text = _time(at=local)
        if local.time() == time():
            text = (local.date() - timedelta(days=1)).isoformat()
        # It is another time when the clocks go back: the same one comes twice.
        if (
            end_date_problem(text=text) is None
            and read_end_date(text=text, zone=zone) == end
        ):
            return text
    return f"{_time(at=in_utc)}Z"


def _time(at: datetime) -> str:
    in_full = at.second or at.microsecond
    return at.replace(tzinfo=None).isoformat(timespec="auto" if in_full else "minutes")


def _value(text: str) -> str:
    return text if re.fullmatch(r"[^\s\"#-][^\s\"]*", text) else _quoted(text=text)


def _quoted(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + escaped.replace("\r", "\\r").replace("\n", "\\n") + '"'
