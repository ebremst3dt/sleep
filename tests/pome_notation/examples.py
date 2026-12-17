"""What the tests of Pome notation share: the names, the time zone and some roles."""

from __future__ import annotations
from datetime import UTC, datetime
from zoneinfo import ZoneInfo
from config import Config
from gui.server.people import OwnRole, Person
from gui.server.pome_notation.cluster import ClusterRoles
from gui.server.pome_notation.parse import (
    ParsedRole,
    ParseNotationResult,
    PomeNotationParser,
)
from gui.server.pome_notation.platform import PomePlatform
from gui.server.pome_notation.writing import write_pome
from postgres.role import Role, RoleName
from role_names import RoleNames
from schema_roles import catalog_create_role, schema_roles
from storing.declaration import PlatformName

ZONE = ZoneInfo("Europe/Stockholm")
# Every setting that is part of a name, so that the environment of who runs it is not.
CONFIG = Config(
    platform_name="platform",
    platform_short_name="slp",
    environment_slug="dev_",
    human_slug="human_",
    service_account_slug="serviceacc_",
)


def names(cluster: str) -> RoleNames:
    return RoleNames(config=CONFIG, cluster=cluster)


def name(short: str, cluster: str = "local") -> RoleName:
    return RoleName(names(cluster=cluster).prefix + short)


RAW_READ, RAW_WRITE = (
    name(short="warehouse_raw_read"),
    name(short="warehouse_raw_write"),
)
MARTS_READ = name(short="warehouse_marts_read")
WAREHOUSE_CREATE = name(short="warehouse_create")
ACCESS = (
    *schema_roles(names=names(cluster="local"), catalog="warehouse", schema="raw"),
    *schema_roles(names=names(cluster="local"), catalog="warehouse", schema="marts"),
    catalog_create_role(names=names(cluster="local"), catalog="warehouse"),
)
# The last moment of 2027-06-30 in Stockholm.
JUNE_ENDS = datetime(2027, 6, 30, 22, tzinfo=UTC)
# Access can last until then: see Settings.latest_end. The last moment of 2029-12-31.
LATEST_END = datetime(2030, 1, 1, tzinfo=ZONE)


def platform(*roles: Role, people: tuple[Person, ...] = ()) -> PomePlatform:
    """One cluster, local, with the access roles and these."""
    return PomePlatform(
        name=PlatformName("platform"),
        clusters=(ClusterRoles(cluster="local", roles=(*ACCESS, *roles)),),
        people=people,
    )


def person(person_id: str, *own: RoleName, shown: str | None = None) -> Person:
    roles = tuple(OwnRole(cluster="local", role=role) for role in own)
    return Person(
        id=person_id,
        name=shown or person_id,
        first_login=None,
        last_login=None,
        roles=roles,
    )


def read(text: str) -> ParseNotationResult:
    return PomeNotationParser(raw_notation_text=text, config=CONFIG, zone=ZONE).parse()


def write(now: PomePlatform) -> str:
    return write_pome(now=now, config=CONFIG, zone=ZONE)


def read_role(text: str) -> ParsedRole:
    """Of a text with one role in the cluster local, and no problems."""
    parsed = read(text=f"--cluster local\n{text}")
    assert parsed.problems == ()
    (cluster,) = parsed.clusters
    (role,) = cluster.roles
    return role


def problems(text: str) -> list[tuple[int, str]]:
    return [(each.line, each.message) for each in read(text=text).problems]
