"""What is written can be read again, and is then the same."""

from __future__ import annotations
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import random
import re
import pytest
from gui.server.granters import Granter
from gui.server.people import OwnRole, Person
from gui.server.pome_notation.changes import GranterChange, find_changes
from gui.server.pome_notation.cluster import ClusterRoles
from gui.server.pome_notation.platform import PomePlatform
from shared.platform import PlatformName
from shared.postgres.role import Role, RoleName
from shared.schema_roles import catalog_create_role, schema_roles
from tests.pome_notation.examples import LATEST_END, names, read, write

TEXTS = ["", " ", "word", "åäö 🍎", '"', "\\", "\\n", "\n", "\r\n", "#", "--role x"]
TEXTS += [" ", " ", "\t", "-p", "a\\", '\\"', "*"]

LONG = {
    "-p": "--parent",
    "-r": "--read",
    "-rw": "--read-write",
    "-c": "--create",
    "-g": "--granter",
}


def made_up_platform(chance: random.Random) -> PomePlatform:
    clusters = tuple(
        ClusterRoles(
            cluster=cluster, roles=made_up_roles(chance=chance, cluster=cluster)
        )
        for cluster in ("archive", "local", "reports")
    )
    people = {f"se-{number}": list[OwnRole]() for number in range(4)} | {'a "b" #': []}
    for declared in clusters:
        for role in declared.roles:
            if role.login and chance.random() < 0.6:
                owner = chance.choice([*people])
                people[owner].append(OwnRole(cluster=declared.cluster, role=role.name))
    granters = tuple(
        Granter(
            cluster=declared.cluster,
            granter=role.name,
            role=other.name,
            until=made_up_end(chance=chance),
        )
        for declared in clusters
        for role in declared.roles
        if role.login
        for other in declared.roles
        if chance.random() < 0.1
    )
    return PomePlatform(
        name=PlatformName("platform"),
        clusters=clusters,
        people=tuple(
            Person(
                id=each,
                name=f"Name of {each}",
                first_login=None,
                last_login=None,
                roles=tuple(own),
            )
            for each, own in people.items()
        ),
        granters=granters,
    )


def made_up_roles(chance: random.Random, cluster: str) -> tuple[Role, ...]:
    """No role is a member of one that comes after it, so none is of itself."""
    of = names(cluster=cluster)
    found = [catalog_create_role(names=of, catalog="warehouse")]
    for schema in ("raw", "staging", "marts"):
        found += schema_roles(names=of, catalog="warehouse", schema=schema)
    for number in range(chance.randrange(12)):
        kind = chance.choice(["human", "service", "team"])
        if kind == "human":
            role_name = of.human(name=f"p{number}")
        elif kind == "service":
            role_name = of.service_account(name=f"s{number}")
        else:
            role_name = of.group(name=f"t{number}")
        parents = chance.sample(
            [each.name for each in found], chance.randrange(min(5, len(found)))
        )
        found.append(
            made_up_role(
                chance=chance,
                role=Role(name=role_name, login=kind != "team"),
                parents=parents,
            )
        )
    chance.shuffle(found)
    return tuple(found)


def made_up_role(chance: random.Random, role: Role, parents: list[RoleName]) -> Role:
    limit = chance.choice([None, None, 0, 5])
    return replace(
        role,
        create_catalog=chance.random() < 0.2,
        unlimited_connections=limit is None,
        connection_limit=limit,
        valid_until=made_up_end(chance=chance) if chance.random() < 0.4 else None,
        member_of=tuple(parents),
        member_until={each: made_up_end(chance=chance) for each in parents},
        comment=(
            "".join(chance.choices(TEXTS, k=chance.randrange(4)))
            if chance.random() < 0.5
            else None
        ),
    )


def made_up_end(chance: random.Random) -> datetime:
    """Some at midnight in Stockholm, and some at any time, to the microsecond."""
    start = datetime(2027, 1, 1, 22, tzinfo=UTC)
    end = start + timedelta(days=chance.randrange(700), hours=chance.randrange(24))
    if chance.random() < 0.3:
        end += timedelta(microseconds=chance.randrange(3_600_000_000))
    return end


@pytest.mark.parametrize("seed", range(150))
def test_nothing_is_lost(seed: int) -> None:
    now = made_up_platform(chance=random.Random(seed))
    parsed = read(text=write(now=now))
    assert parsed.problems == ()
    for restore in (True, False):
        changes = find_changes(
            parsed=parsed,
            now=now,
            restore=restore,
            create_catalogs=True,
            latest_end=LATEST_END,
        )
        assert (changes.clusters, changes.people) == ((), ())
        assert changes.granters == GranterChange(before=(), after=())
        assert (changes.notes, changes.problems) == ((), ())


@pytest.mark.parametrize("seed", range(50))
def test_everything_comes_back(seed: int) -> None:
    """From a platform where there is nothing but the access roles."""
    then = made_up_platform(chance=random.Random(seed))
    empty = PomePlatform(
        name=PlatformName("platform"),
        clusters=tuple(
            ClusterRoles(
                cluster=each.cluster,
                roles=tuple(role for role in each.roles if "_warehouse_" in role.name),
            )
            for each in then.clusters
        ),
        people=(),
    )
    changes = find_changes(
        parsed=read(text=write(now=then)),
        now=empty,
        restore=True,
        create_catalogs=True,
        latest_end=LATEST_END,
    )
    assert (changes.notes, changes.problems) == ((), ())
    assert {*changes.granters.after} == {*then.granters}
    saved = {role.name: role for change in changes.clusters for role in change.saved}
    for declared in then.clusters:
        for role in declared.roles:
            if "_warehouse_" in role.name:
                assert role.name not in saved
                continue
            in_order = replace(role, member_of=tuple(sorted(role.member_of)))
            assert saved[role.name] == in_order
    assert {change.person.id: {*change.roles} for change in changes.people} == {
        person.id: {*person.roles} for person in then.people if person.roles
    }


@pytest.mark.parametrize("seed", range(50))
def test_long_flags_say_the_same(seed: int) -> None:
    short = write(now=made_up_platform(chance=random.Random(seed)))
    long = re.sub(
        r"^  (-p|-rw|-r|-c|-g) |(?<= )-L(?= \d)",
        lambda found: f"  {LONG[found[1]]} " if found[1] else "--connection-limit",
        short,
        flags=re.MULTILINE,
    )
    assert not re.search(r"^  -[a-z]", long, re.MULTILINE)
    assert read(text=long) == read(text=short)
