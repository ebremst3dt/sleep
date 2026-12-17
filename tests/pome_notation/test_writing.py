from __future__ import annotations
from dataclasses import replace
from datetime import UTC, datetime
import pytest
from gui.server.granters import Granter
from gui.server.pome_notation.cluster import ClusterRoles
from gui.server.pome_notation.platform import PomePlatform
from gui.server.pome_notation.writing import write_pome
from shared.platform import PlatformName
from shared.postgres.role import Role, RoleName
from shared.role_names import RoleNames
from tests.pome_notation.examples import (
    ACCESS,
    CONFIG,
    JUNE_ENDS,
    MARTS_READ,
    RAW_READ,
    RAW_WRITE,
    WAREHOUSE_CREATE,
    ZONE,
    name,
    person,
    platform,
    write,
)


def body(now: PomePlatform) -> list[str]:
    """The lines without the key at the top."""
    return [line for line in write(now=now).splitlines() if line and line[0] != "#"]


def test_the_whole_of_it() -> None:
    now = platform(
        Role(name=name(short="team"), member_of=(MARTS_READ,)),
        Role(
            name=name(short="human_alice"),
            login=True,
            create_catalog=True,
            unlimited_connections=False,
            connection_limit=5,
            valid_until=datetime(2027, 1, 31, 23, tzinfo=UTC),
            member_of=(name(short="team"), RAW_WRITE, WAREHOUSE_CREATE),
            member_until={RAW_WRITE: JUNE_ENDS},
            comment="consultant",
        ),
        people=(person("se23-ab12", name(short="human_alice"), shown="Alice"),),
    )
    assert body(now=now) == [
        "--cluster local",
        "--role team",
        "  -r warehouse_marts",
        "--role human_alice --id se23-ab12 -L 5 --password-exp 2027-01-31 "
        '--comment "consultant"',
        "  -p team",
        "  -c warehouse",
        "  -rw warehouse_raw:2027-06-30",
        "  -c *",
    ]


def test_starts_with_the_platform_and_a_key() -> None:
    first, *rest = write(now=platform()).splitlines()
    assert first == "# Pome notation, platform platform"
    key = "\n".join(line for line in rest if line.startswith("#"))
    for flag in ("--cluster", "--role", "--id", "-L", "--password-exp", "--comment"):
        assert flag in key
    for flag in ("-p", "-r", "-rw", "-c", "-c *", "-g", ":date"):
        assert flag in key
    for flag in ("--parent", "--read", "--read-write", "--create", "--granter"):
        assert flag in key
    assert "--connection-limit" in key


def test_teams_then_people_then_programs() -> None:
    now = platform(
        Role(name=name(short="serviceacc_a"), login=True),
        Role(name=name(short="human_b"), login=True),
        Role(name=name(short="z")),
        Role(name=name(short="human_a"), login=True),
    )
    assert body(now=now)[1:] == [
        "--role z",
        "--role human_a",
        "--role human_b",
        "--role serviceacc_a",
    ]


def test_people_come_before_programs_whatever_they_are_called() -> None:
    config = replace(CONFIG, human_slug="person_", service_account_slug="app_")
    of = RoleNames(config=config, cluster="local")
    now = platform(
        Role(name=of.service_account(name="a"), login=True),
        Role(name=of.human(name="b"), login=True),
    )
    text = write_pome(now=now, config=config, zone=ZONE)
    assert text.index("--role person_b") < text.index("--role app_a")


def test_same_text_whatever_order_the_roles_come_in() -> None:
    roles = (
        Role(name=name(short="a"), member_of=(RAW_READ, MARTS_READ)),
        Role(name=name(short="b")),
    )
    turned = replace(roles[0], member_of=(MARTS_READ, RAW_READ))
    assert write(now=platform(*roles)) == write(now=platform(roles[1], turned))


def test_clusters_without_roles_are_there() -> None:
    now = PomePlatform(
        name=PlatformName("platform"),
        clusters=(
            ClusterRoles(cluster="a", roles=()),
            ClusterRoles(cluster="b", roles=()),
        ),
        people=(),
    )
    assert body(now=now) == ["--cluster a", "--cluster b"]


def test_access_roles_are_left_out_unless_they_were_changed() -> None:
    assert body(now=platform()) == ["--cluster local"]
    changed = (replace(ACCESS[0], comment="special"), *ACCESS[1:])
    now = PomePlatform(
        name=PlatformName("platform"),
        clusters=(ClusterRoles(cluster="local", roles=changed),),
        people=(),
    )
    assert body(now=now)[1:] == ['--role warehouse_raw_read --comment "special"']


def test_role_that_only_looks_like_an_access_role_is_a_parent() -> None:
    now = platform(
        Role(name=name(short="odd_read")),
        Role(name=name(short="x"), member_of=(name(short="odd_read"),)),
    )
    assert body(now=now)[1:] == ["--role odd_read", "--role x", "  -p odd_read"]


def test_passwords_and_what_the_app_does_not_edit_are_never_in_it() -> None:
    role = Role(
        name=name(short="human_x"),
        login=True,
        superuser=True,
        create_role=True,
        replication=True,
        bypass_rls=True,
        hashed_password="SCRAM-SHA-256$4096:c2FsdA==$a2V5:a2V5",
        config={"search_path": "secret_path"},
    )
    assert body(now=platform(role))[1:] == ["--role human_x"]
    for word in ("SCRAM", "superuser", "replication", "secret_path"):
        assert word not in write(now=platform(role))


def test_granters_come_last_and_by_name() -> None:
    dana = Role(name=name(short="human_dana"), login=True, member_of=(RAW_READ,))
    now = platform(dana, Role(name=name(short="team")))
    granters = (
        Granter(cluster="local", granter=dana.name, role=RAW_READ, until=JUNE_ENDS),
        Granter(
            cluster="local", granter=dana.name, role=name(short="team"), until=JUNE_ENDS
        ),
        Granter(
            cluster="reports",
            granter=dana.name,
            role=name(short="team"),
            until=JUNE_ENDS,
        ),
    )
    assert body(now=replace(now, granters=granters))[2:] == [
        "--role human_dana",
        "  -r warehouse_raw",
        "  -g team:2027-06-30",
        "  -g warehouse_raw_read:2027-06-30",
    ]


def test_role_of_another_platform_keeps_its_whole_name() -> None:
    role = Role(name=name(short="x"), member_of=(RoleName("other_team"),))
    assert body(now=platform(role))[2] == "  -p other_team"


@pytest.mark.parametrize(
    ("end", "text"),
    [
        (datetime(2027, 6, 30, 22, tzinfo=UTC), "2027-06-30"),
        (datetime(2027, 1, 31, 23, tzinfo=UTC), "2027-01-31"),
        (datetime(2027, 6, 30, 13, 30, tzinfo=UTC), "2027-06-30T15:30"),
        (datetime(2027, 6, 30, 13, 30, 5, tzinfo=UTC), "2027-06-30T15:30:05"),
        # Half past two comes twice when the clocks go back. Only the first can be said
        # in local time.
        (datetime(2027, 10, 31, 0, 30, tzinfo=UTC), "2027-10-31T02:30"),
        (datetime(2027, 10, 31, 1, 30, tzinfo=UTC), "2027-10-31T01:30Z"),
        # The first day there is, which in New York starts in a year there is not.
        (datetime(1, 1, 1, 12, tzinfo=UTC), "0001-01-01T12:00Z"),
        # The last year there is, where Stockholm has come to the next.
        (datetime(9999, 12, 31, 23, 30, tzinfo=UTC), "9999-12-31T23:30Z"),
    ],
)
def test_ends(end: datetime, text: str) -> None:
    role = Role(name=name(short="human_x"), login=True, valid_until=end)
    assert body(now=platform(role))[1:] == [f"--role human_x --password-exp {text}"]


@pytest.mark.parametrize(
    ("comment", "text"),
    [
        ("", '""'),
        ("word", '"word"'),
        ('a "quote"', r'"a \"quote\""'),
        ("two\r\nlines", r'"two\r\nlines"'),
        ("back\\slash", r'"back\\slash"'),
    ],
)
def test_comments_are_quoted_and_on_one_line(comment: str, text: str) -> None:
    assert body(now=platform(Role(name=name(short="x"), comment=comment)))[1:] == [
        f"--role x --comment {text}"
    ]


@pytest.mark.parametrize(
    ("person_id", "text"),
    [("se23-ab12", "se23-ab12"), ("a b", '"a b"'), ("-x", '"-x"'), ("#1", '"#1"')],
)
def test_ids_are_quoted_when_they_have_to_be(person_id: str, text: str) -> None:
    role = Role(name=name(short="human_x"), login=True)
    now = platform(role, people=(person(person_id, role.name),))
    assert body(now=now)[1:] == [f"--role human_x --id {text}"]
