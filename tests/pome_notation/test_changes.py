from __future__ import annotations
from dataclasses import replace
from datetime import timedelta
import pytest
from gui.server.granters import Granter
from gui.server.pome_notation.changes import Changes, GranterChange, find_changes
from gui.server.pome_notation.cluster import ClusterRoles
from gui.server.pome_notation.platform import PomePlatform
from shared.platform import PlatformName
from shared.postgres.role import Role
from tests.pome_notation.examples import (
    ACCESS,
    JUNE_ENDS,
    LATEST_END,
    MARTS_READ,
    RAW_READ,
    RAW_WRITE,
    WAREHOUSE_CREATE,
    name,
    person,
    platform,
    read,
)

TEAM = Role(
    name=name(short="team"),
    member_of=(MARTS_READ,),
    member_until={MARTS_READ: JUNE_ENDS},
)
ALICE = Role(
    name=name(short="human_alice"),
    login=True,
    member_of=(TEAM.name,),
    member_until={TEAM.name: JUNE_ENDS},
)
BOB = Role(name=name(short="human_bob"), login=True)
NOW = platform(TEAM, ALICE, BOB)


def import_text(
    text: str, now: PomePlatform = NOW, create_catalogs: bool = True
) -> Changes:
    parsed = read(text=f"--cluster local\n{text}")
    return find_changes(
        parsed=parsed,
        now=now,
        restore=False,
        create_catalogs=create_catalogs,
        latest_end=LATEST_END,
    )


def restore_text(
    text: str, now: PomePlatform = NOW, create_catalogs: bool = True
) -> Changes:
    parsed = read(text=f"--cluster local\n{text}")
    return find_changes(
        parsed=parsed,
        now=now,
        restore=True,
        create_catalogs=create_catalogs,
        latest_end=LATEST_END,
    )


def saved(changes: Changes) -> list[Role]:
    return [role for change in changes.clusters for role in change.saved]


def deleted(changes: Changes) -> list[Role]:
    return [role for change in changes.clusters for role in change.deleted]


def found(changes: Changes) -> list[tuple[int, str]]:
    return [(each.line, each.message) for each in changes.problems]


NOTHING = Changes(
    clusters=(),
    people=(),
    granters=GranterChange(before=(), after=()),
    notes=(),
    problems=(),
)
END = ":2027-06-30"
ALL = (
    f"--role team -r warehouse_marts{END}\n--role human_alice -p team{END}\n"
    "--role human_bob"
)


# Import


def test_import_of_what_is_there_changes_nothing() -> None:
    assert import_text(text=ALL) == NOTHING


def test_import_makes_a_role_exactly_what_it_says() -> None:
    changes = import_text(text="--role human_alice -r warehouse_raw:2027-06-30")
    assert saved(changes=changes) == [
        replace(ALICE, member_of=(RAW_READ,), member_until={RAW_READ: JUNE_ENDS})
    ]


def test_import_leaves_other_roles_alone() -> None:
    changes = import_text(text=f"--role human_new -p team{END}")
    assert saved(changes=changes) == [replace(ALICE, name=name(short="human_new"))]
    assert deleted(changes=changes) == []


def test_import_can_have_new_roles_as_parents_in_any_order() -> None:
    changes = import_text(text="--role human_new -p newteam:2027-06-30\n--role newteam")
    assert found(changes=changes) == []
    assert len(saved(changes=changes)) == 2


def test_import_of_something_that_does_not_exist_is_a_problem() -> None:
    text = "--role x\n  -p nope\n  -r warehouse_nope\n  -rw a_b\n  -c nope"
    assert found(changes=import_text(text=text)) == [
        (3, "there is no role nope"),
        (4, "there is no schema warehouse_nope"),
        (5, "there is no schema a_b"),
        (6, "there is no catalog nope"),
    ]


def test_import_to_a_cluster_that_does_not_exist_is_a_problem() -> None:
    changes = find_changes(
        parsed=read(text="--cluster nope\n--role x"),
        now=NOW,
        restore=False,
        create_catalogs=True,
        latest_end=LATEST_END,
    )
    assert found(changes=changes) == [(1, "there is no cluster nope")]
    assert changes.clusters == ()


def test_problems_of_the_text_are_kept_and_in_order() -> None:
    changes = import_text(text="--role x -p nope\n--role y -q z\n--role z -p nope")
    assert [line for line, _ in found(changes=changes)] == [2, 3, 4]


# Roles that are members of themselves


def test_role_cannot_be_a_member_of_itself() -> None:
    assert found(changes=import_text(text="--role x -p x:2027-06-30")) == [
        (2, "role x is itself a member of this role")
    ]


def test_circle_in_the_text() -> None:
    end = ":2027-06-30"
    changes = import_text(
        text=f"--role a -p b{end}\n--role b -p c{end}\n--role c -p a{end}"
    )
    assert [line for line, _ in found(changes=changes)] == [2, 3, 4]


def test_circle_through_a_role_that_is_not_in_the_text() -> None:
    now = platform(TEAM, Role(name=name(short="sub"), member_of=(TEAM.name,)))
    assert found(
        changes=import_text(text="--role team -p sub:2027-06-30", now=now)
    ) == [(2, "role sub is itself a member of this role")]


def test_circle_through_an_access_role() -> None:
    changes = import_text(text="--role warehouse_raw_read -rw warehouse_raw:2027-06-30")
    assert found(changes=changes) == [
        (2, "schema warehouse_raw is itself a member of this role")
    ]


# End dates


def test_membership_must_end() -> None:
    """Also one that is there already without an end."""
    endless = replace(ALICE, member_until={})
    text = "--role human_alice\n  -p team\n--role team"
    for now in (NOW, platform(TEAM, endless), platform()):
        for look in (import_text, restore_text):
            assert found(changes=look(text=text, now=now)) == [
                (3, "role team needs an end date, such as :2027-06-30")
            ]


def test_granter_must_end() -> None:
    for look in (import_text, restore_text):
        changes = look(text="--role human_bob\n  -g team\n--role team")
        assert found(changes=changes) == [
            (3, "role team needs an end date, such as :2027-06-30")
        ]
        assert changes.granters == GranterChange(before=(), after=())


@pytest.mark.parametrize("flag", ["-p", "-g"])
def test_wrong_end_is_one_problem(flag: str) -> None:
    """What else is wrong with the same line is still found."""
    wrong = (3, "'2027-02-30' is not a date such as 2027-06-30")
    for parent, others in (
        ("team", []),
        ("nope", [(3, "there is no role nope")]),
    ):
        text = f"--role human_bob\n  {flag} {parent}:2027-02-30"
        assert found(changes=import_text(text=text)) == [wrong, *others]


def test_write_role_of_a_schema_is_in_its_read_role_without_an_end() -> None:
    changes = import_text(
        text="--role warehouse_raw_write -r warehouse_raw --comment x"
    )
    assert found(changes=changes) == []
    assert [role.name for role in saved(changes=changes)] == [RAW_WRITE]
    changes = import_text(text="--role warehouse_raw_write\n  -r warehouse_marts")
    assert [line for line, _ in found(changes=changes)] == [3]


# What the app does not edit


def test_superuser_and_the_like_stay_as_they_are() -> None:
    boss = Role(
        name=name(short="human_boss"), login=True, superuser=True, bypass_rls=True
    )
    for look in (import_text, restore_text):
        (role,) = saved(
            changes=look(text='--role human_boss --comment "x"', now=platform(boss))
        )
        assert role == replace(boss, comment="x")


def test_new_role_never_has_them() -> None:
    (role,) = saved(changes=import_text(text="--role human_new -c *"))
    assert role == Role(name=name(short="human_new"), login=True, create_catalog=True)


def test_password_is_not_part_of_the_comparison() -> None:
    now = platform(
        replace(BOB, hashed_password="SCRAM-SHA-256$4096:c2FsdA==$a2V5:a2V5")
    )
    assert import_text(text="--role human_bob", now=now).clusters == ()


# Creating catalogs, when it is turned off


def test_create_catalogs_turned_off() -> None:
    refused = import_text(text="--role human_bob -c *", create_catalogs=False)
    ((line, message),) = found(changes=refused)
    assert line == 2
    assert "turned off" in message
    restored = restore_text(text=f"{ALL} -c *", create_catalogs=False)
    assert restored.clusters == ()
    assert len(restored.notes) == 1


def test_create_catalogs_turned_off_is_kept_by_who_has_it() -> None:
    now = platform(replace(BOB, create_catalog=True))
    changes = import_text(text="--role human_bob -c *", now=now, create_catalogs=False)
    assert changes == NOTHING


# Restore


def test_restore_of_what_is_there_changes_nothing() -> None:
    assert restore_text(text=ALL) == NOTHING


def test_restore_deletes_what_is_not_in_it() -> None:
    changes = restore_text(text=f"--role team -r warehouse_marts{END}")
    assert saved(changes=changes) == []
    assert deleted(changes=changes) == [ALICE, BOB]


def test_restore_never_deletes_an_access_role() -> None:
    assert deleted(changes=restore_text(text="")) == [TEAM, ALICE, BOB]


def test_restore_makes_a_changed_access_role_what_it_was() -> None:
    changed = (replace(ACCESS[0], comment="x", member_of=(WAREHOUSE_CREATE,)),)
    now = PomePlatform(
        name=PlatformName("p"),
        clusters=(ClusterRoles(cluster="local", roles=(*changed, *ACCESS[1:])),),
        people=(),
    )
    assert saved(changes=restore_text(text="", now=now)) == [ACCESS[0]]


def test_restore_leaves_out_what_no_longer_exists_and_says_so() -> None:
    changes = restore_text(text=f"{ALL} -r warehouse_gone -r warehouse_raw:2027-06-30")
    assert found(changes=changes) == []
    assert saved(changes=changes) == [
        replace(BOB, member_of=(RAW_READ,), member_until={RAW_READ: JUNE_ENDS})
    ]
    (note,) = changes.notes
    assert "there is no schema warehouse_gone" in note


def test_restore_counts_a_role_that_it_deletes_as_gone() -> None:
    changes = restore_text(text=f"--role human_alice -p team{END}")
    assert saved(changes=changes) == [replace(ALICE, member_of=(), member_until={})]
    assert TEAM in deleted(changes=changes)


def test_restore_leaves_clusters_that_are_not_in_it_alone() -> None:
    other = ClusterRoles(
        cluster="reports", roles=(Role(name=name(short="x", cluster="reports")),)
    )
    now = replace(NOW, clusters=(*NOW.clusters, other))
    changes = restore_text(text=ALL, now=now)
    assert changes.clusters == ()
    assert changes.notes == ("cluster reports is not in it: not changed",)


def test_restore_of_a_cluster_that_is_gone() -> None:
    changes = find_changes(
        parsed=read(text="--cluster nope\n--role x"),
        now=NOW,
        restore=True,
        create_catalogs=True,
        latest_end=LATEST_END,
    )
    assert found(changes=changes) == []
    assert changes.clusters == ()
    assert "there is no cluster nope: left out" in changes.notes


# People


ADA = person("se-ada", ALICE.name, shown="Ada")


def people(changes: Changes) -> dict[str, list[str]]:
    return {each.person.id: [own.role for own in each.roles] for each in changes.people}


def test_id_ties_a_role_to_someone_who_has_logged_in() -> None:
    now = replace(NOW, people=(ADA,))
    assert people(
        changes=import_text(text="--role human_bob --id SE-ADA", now=now)
    ) == {"se-ada": [ALICE.name, BOB.name]}


def test_id_of_someone_who_has_not_logged_in() -> None:
    (change,) = import_text(text="--role human_bob --id SE-NEW").people
    assert (change.person.id, change.person.first_login) == ("se-new", None)
    assert [own.role for own in change.roles] == [BOB.name]


def test_role_can_go_from_one_person_to_another() -> None:
    now = replace(NOW, people=(ADA,))
    assert people(
        changes=import_text(text="--role human_alice -p team --id se-new", now=now)
    ) == {
        "se-ada": [],
        "se-new": [ALICE.name],
    }


def test_role_without_an_id_is_nobodys() -> None:
    now = replace(NOW, people=(ADA,))
    assert people(changes=import_text(text="--role human_alice -p team", now=now)) == {
        "se-ada": []
    }


def test_import_leaves_whose_the_other_roles_are_alone() -> None:
    assert (
        people(
            changes=import_text(
                text="--role human_bob", now=replace(NOW, people=(ADA,))
            )
        )
        == {}
    )


def test_restore_unties_the_roles_that_it_deletes() -> None:
    assert people(changes=restore_text(text="", now=replace(NOW, people=(ADA,)))) == {
        "se-ada": []
    }


# Granters


MAY_ENDS = JUNE_ENDS - timedelta(days=30)
BOB_GRANTS = Granter(cluster="local", granter=BOB.name, role=TEAM.name, until=MAY_ENDS)
WITH_BOB = replace(NOW, granters=(BOB_GRANTS,))


def test_granter_is_added() -> None:
    changes = import_text(text=f"--role human_alice -p team{END} -g team{END}")
    alice = Granter(
        cluster="local", granter=ALICE.name, role=TEAM.name, until=JUNE_ENDS
    )
    assert changes.granters == GranterChange(before=(), after=(alice,))
    assert changes.clusters == ()


def test_granter_of_a_schema() -> None:
    changes = import_text(text=f"--role human_bob -g warehouse_raw_read{END}")
    assert [each.role for each in changes.granters.after] == [RAW_READ]


def test_granter_that_is_not_written_is_no_longer_one() -> None:
    for look in (import_text, restore_text):
        assert look(text=ALL, now=WITH_BOB).granters == GranterChange(
            before=(BOB_GRANTS,), after=()
        )


def test_granter_with_another_end_replaces_the_one_before() -> None:
    changes = import_text(text="--role human_bob -g team:2027-06-30", now=WITH_BOB)
    later = replace(BOB_GRANTS, until=JUNE_ENDS)
    assert changes.granters == GranterChange(before=(BOB_GRANTS,), after=(later,))


def test_import_leaves_other_granters_alone_and_restore_does_not() -> None:
    text = ALL.removesuffix("\n--role human_bob")
    assert import_text(text=text, now=WITH_BOB).granters == GranterChange(
        before=(), after=()
    )
    assert restore_text(text=text, now=WITH_BOB).granters == GranterChange(
        before=(BOB_GRANTS,), after=()
    )


def test_granters_in_other_clusters_are_left_alone() -> None:
    other = Granter(
        cluster="reports",
        granter=name(short="human_x", cluster="reports"),
        role=name(short="x", cluster="reports"),
        until=JUNE_ENDS,
    )
    now = replace(NOW, granters=(other,))
    assert restore_text(text="", now=now).granters == GranterChange(before=(), after=())


def test_granter_of_a_role_that_does_not_exist() -> None:
    changes = import_text(text="--role human_bob\n  -g nope")
    assert found(changes=changes) == [(3, "there is no role nope")]
    restored = restore_text(text=f"{ALL} -g nope")
    assert found(changes=restored) == []
    assert restored.granters == GranterChange(before=(), after=())
    assert "there is no role nope" in restored.notes[0]


def test_role_can_be_both_a_member_and_a_granter() -> None:
    assert (
        found(changes=import_text(text=f"--role human_alice -p team{END} -g team{END}"))
        == []
    )


# Where one cluster could not be saved


def test_outside_leaves_a_cluster_as_it_is() -> None:
    other = ClusterRoles(
        cluster="reports",
        roles=(Role(name=name(short="human_x", cluster="reports"), login=True),),
    )
    now = replace(NOW, clusters=(*NOW.clusters, other), people=(ADA,))
    text = """--cluster local --role human_alice --id se-new
        -r warehouse_raw:2027-06-30 -g team:2027-06-30
        --cluster reports --role human_x --id se-ada --comment x"""
    changes = find_changes(
        parsed=read(text=text),
        now=now,
        restore=False,
        create_catalogs=True,
        latest_end=LATEST_END,
    )
    assert len(changes.clusters) == 2
    left = changes.outside(clusters={"local"})
    assert [each.cluster for each in left.clusters] == ["reports"]
    assert left.granters == GranterChange(before=(), after=())
    assert people(changes=left) == {
        "se-ada": [name(short="human_x", cluster="reports"), ALICE.name]
    }
    assert changes.outside(clusters=()) == changes


# What is shown


def test_difference_says_what_changes_for_each_role() -> None:
    text = f"--role team -rw warehouse_raw{END}\n--role human_new --id se-9"
    shown = import_text(text=text).difference(now=NOW)
    (cluster,) = shown.clusters
    team, new = cluster.saved
    assert (cluster.cluster, cluster.deleted) == ("local", ())
    assert (team.role, team.is_new) == (TEAM.name, False)
    assert any(RAW_WRITE in line for line in team.lines)
    assert any(MARTS_READ in line for line in team.lines)
    assert (new.role, new.is_new) == (name(short="human_new"), True)
    assert [each.name for each in shown.people] == ["se-9"]


def test_difference_says_who_the_granters_are() -> None:
    changes = import_text(text=f"--role human_alice -p team{END} -g team{END}")
    assert changes.difference(now=NOW).granters == (
        f"{ALICE.name} is a granter of {TEAM.name} until 2027-06-30",
    )
    gone = import_text(text="--role human_bob", now=WITH_BOB)
    assert gone.difference(now=WITH_BOB).granters == (
        f"{BOB.name} is no longer a granter of {TEAM.name}",
    )


TOO_LATE = "the last day can be 2029-12-31 at the latest"


def test_the_last_day_there_can_be() -> None:
    changes = import_text(text="--role human_bob -p team:2029-12-31 -g team:2029-12-31")
    assert changes.problems == ()
    (bob,) = saved(changes=changes)
    assert bob.member_until == {TEAM.name: LATEST_END}


def test_import_refuses_access_for_too_long() -> None:
    changes = import_text(
        text="--role human_bob\n-p team:2030-01-01\n-g team:2030-01-01"
    )
    assert [(each.line, each.message) for each in changes.problems] == [
        (3, f"role team: {TOO_LATE}"),
        (4, f"role team: {TOO_LATE}"),
    ]


def test_restore_makes_access_for_too_long_shorter() -> None:
    text = f"{ALL} -p team:2030-01-01 -g team:2030-01-01"
    changes = restore_text(text=text)
    assert changes.problems == ()
    assert len(changes.notes) == 2
    assert all(TOO_LATE in note for note in changes.notes)
    (bob,) = saved(changes=changes)
    assert bob.member_until == {TEAM.name: LATEST_END}
    (granter,) = changes.granters.after
    assert granter.until == LATEST_END


def test_access_for_too_long_is_kept_by_who_has_it() -> None:
    late = LATEST_END + timedelta(days=100)
    bob = replace(BOB, member_of=(TEAM.name,), member_until={TEAM.name: late})
    now = replace(
        platform(TEAM, ALICE, bob),
        granters=(
            Granter(cluster="local", granter=BOB.name, role=TEAM.name, until=late),
        ),
    )
    day = (late - timedelta(days=1)).date()
    changes = import_text(text=f"--role human_bob -p team:{day} -g team:{day}", now=now)
    assert (changes.problems, changes.clusters) == ((), ())
    assert changes.granters == GranterChange(before=(), after=())


@pytest.mark.parametrize("flag", ["-p team", "-r warehouse_raw", "-g team"])
def test_removing_is_only_for_a_request(flag: str) -> None:
    text = f"--role human_alice {flag}:remove"
    for changes in (import_text(text=text), restore_text(text=text)):
        (problem,) = changes.problems
        assert ":remove is only for a request" in problem.message


# The whole messages, and the order of what is found


def test_the_whole_notes_of_a_restore() -> None:
    text = f"{ALL} -p team:2030-01-01 -r warehouse_gone"
    assert restore_text(text=text).notes == (
        f"{BOB.name}: there is no schema warehouse_gone: left out",
        f"{BOB.name}: role team: {TOO_LATE}: made shorter",
    )


def test_the_whole_message_of_removing() -> None:
    changes = import_text(text="--role human_alice -p team:remove")
    assert found(changes=changes) == [
        (
            2,
            "role team:remove is only for a request: "
            "leave it out here, and the role loses it",
        )
    ]


def test_import_says_nothing_of_the_clusters_that_are_not_in_it() -> None:
    other = ClusterRoles(cluster="reports", roles=())
    now = replace(NOW, clusters=(*NOW.clusters, other))
    assert import_text(text=ALL, now=now) == NOTHING


def test_a_cluster_that_does_not_exist_gives_nobody_a_role() -> None:
    for restore in (True, False):
        changes = find_changes(
            parsed=read(
                text="--cluster nope --role human_x --id se-x\n"
                "--cluster local --role human_bob --id se-bob"
            ),
            now=platform(BOB),
            restore=restore,
            create_catalogs=True,
            latest_end=LATEST_END,
        )
        assert people(changes=changes) == {"se-bob": [BOB.name]}


def test_people_come_by_name_and_their_roles_too() -> None:
    now = replace(NOW, people=(person("se-1", shown="bo"), person("se-2", shown="Ada")))
    changes = import_text(
        text="--role human_x --id se-1\n--role human_c --id se-2\n"
        "--role human_b --id se-1",
        now=now,
    )
    assert [each.person.name for each in changes.people] == ["Ada", "bo"]
    assert people(changes=changes)["se-1"] == [
        name(short="human_b"),
        name(short="human_x"),
    ]


def test_granters_come_by_name() -> None:
    changes = import_text(
        text=f"--role human_bob -g warehouse_raw_read{END} -g team{END}\n"
        f"--role human_alice -p team{END} -g warehouse_raw_read{END} -g team{END}"
    )
    assert [(each.granter, each.role) for each in changes.granters.after] == [
        (ALICE.name, TEAM.name),
        (ALICE.name, RAW_READ),
        (BOB.name, TEAM.name),
        (BOB.name, RAW_READ),
    ]


def test_outside_also_keeps_the_granters_that_go_away() -> None:
    changes = import_text(text="--role human_bob", now=WITH_BOB)
    assert changes.granters.before == (BOB_GRANTS,)
    assert changes.outside(clusters={"local"}).granters.before == ()
    assert changes.outside(clusters={"reports"}).granters.before == (BOB_GRANTS,)


def test_long_flags_change_the_same() -> None:
    short = f"--role human_bob -p team{END} -rw warehouse_raw{END} -g team{END} -L 5"
    long = (
        f"--role human_bob --parent team{END} --read-write warehouse_raw{END} "
        f"--granter team{END} --connection-limit 5"
    )
    assert import_text(text=long) == import_text(text=short)
    assert saved(changes=import_text(text=long)) != []
