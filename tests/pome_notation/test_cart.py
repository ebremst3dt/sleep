from __future__ import annotations
from dataclasses import replace
from datetime import UTC, datetime
import pytest
from gui.server.pome_notation.cart import CartChanges, find_cart_changes
from gui.server.requests import Change, ChangeKind
from gui.server.reviews import RoleRules
from shared.postgres.role import Role, RoleName
from tests.pome_notation.examples import (
    ACCESS,
    JUNE_ENDS,
    LATEST_END,
    MARTS_READ,
    RAW_READ,
    RAW_WRITE,
    WAREHOUSE_CREATE,
    name,
    names,
    read,
)

NOW = datetime(2026, 12, 16, tzinfo=UTC)
ALICE = Role(
    name=name(short="human_alice"),
    login=True,
    member_of=(MARTS_READ,),
    member_until={MARTS_READ: JUNE_ENDS},
    comment="consultant",
)
TEAM = name(short="team")
STAFF = Role(
    name=name(short="staff"),
    member_of=(RAW_WRITE,),
    member_until={RAW_WRITE: JUNE_ENDS},
)
BOB = Role(
    name=name(short="human_bob2"),
    login=True,
    member_of=(STAFF.name,),
    member_until={STAFF.name: JUNE_ENDS},
)


def ask(
    text: str,
    cart: tuple[Change, ...] = (),
    create_catalogs: bool = True,
    declared: tuple[Role, ...] = (),
) -> CartChanges:
    (cluster,) = read(text=f"--cluster local\n{text}").clusters
    return find_cart_changes(
        cluster=cluster,
        cart=cart,
        declared=(*ACCESS, ALICE, STAFF, BOB, *declared),
        rules=RoleRules(
            names=names(cluster="local"),
            create_catalogs=create_catalogs,
            latest_end=LATEST_END,
        ),
        now=NOW,
    )


def join(role: RoleName, parent: RoleName) -> Change:
    return Change(
        kind=ChangeKind.JOIN,
        role=role,
        parent=parent,
        until=JUNE_ENDS,
        cluster="local",
    )


def leave(role: RoleName, parent: RoleName) -> Change:
    return Change(kind=ChangeKind.LEAVE, role=role, parent=parent, cluster="local")


def create(role: RoleName, login: bool, create_catalog: bool = False) -> Change:
    return Change(
        kind=ChangeKind.CREATE,
        role=role,
        login=login,
        create_catalog=create_catalog,
        cluster="local",
    )


def test_only_adds_what_is_written() -> None:
    found = ask(text="--role human_alice -r warehouse_raw:2027-06-30")
    assert found == CartChanges(
        changes=(join(role=ALICE.name, parent=RAW_READ),), problems=()
    )


def test_what_the_role_has_is_left_out() -> None:
    found = ask(
        text="--role human_alice --comment consultant -r warehouse_marts:2027-06-30"
    )
    assert found == CartChanges(changes=(), problems=())


def test_a_role_that_does_not_exist_is_asked_for() -> None:
    found = ask(text="--role human_bob -c * -c warehouse:2027-06-30")
    bob = name(short="human_bob")
    assert found == CartChanges(
        changes=(
            create(role=bob, login=True, create_catalog=True),
            join(role=bob, parent=WAREHOUSE_CREATE),
        ),
        problems=(),
    )


def test_a_parent_role_can_come_further_down() -> None:
    found = ask(text="--role human_alice -p team:2027-06-30\n--role team")
    assert found.problems == ()
    assert len(found.changes) == 2


def test_a_parent_role_can_be_in_the_cart() -> None:
    in_cart = replace(create(role=TEAM, login=False), id=7)
    found = ask(text="--role human_alice -p team:2027-06-30", cart=(in_cart,))
    assert found.problems == ()


def test_goes_before_the_same_membership_in_the_cart() -> None:
    in_cart = replace(join(role=ALICE.name, parent=RAW_READ), id=7)
    found = ask(text="--role human_alice -r warehouse_raw:2027-03-31", cart=(in_cart,))
    assert found.problems == ()
    assert len(found.changes) == 1


@pytest.mark.parametrize(
    "written",
    [
        "--id SE1-A",
        "-L 5",
        "--password-exp 2027-01-31",
        "--comment x",
        "-g team:2027-06-30",
    ],
)
def test_what_only_an_admin_sets(written: str) -> None:
    (problem,) = ask(text=f"--role human_alice {written}").problems
    assert problem.line == 2
    flag = written.split()[0]
    assert problem.message.startswith(flag)
    assert "cannot be asked for in a request" in problem.message


def test_creating_catalogs_is_only_for_a_new_role() -> None:
    (problem,) = ask(text="--role human_alice -c *").problems
    assert problem.message.startswith(
        "-c * (--create *) for a role that exists cannot be asked"
    )


def test_creating_catalogs_can_be_turned_off() -> None:
    (problem,) = ask(text="--role human_bob -c *", create_catalogs=False).problems
    assert "turned off" in problem.message


@pytest.mark.parametrize(
    ("written", "message"),
    [
        ("-r warehouse_raw", "needs an end date"),
        ("-r warehouse_raw:2026-01-01", "has passed"),
        ("-r warehouse_raw:2031-01-01", "at the latest"),
        ("-r warehouse_nope:2027-06-30", "there is no schema warehouse_nope"),
        ("-r warehouse_marts:2027-03-31", "for at least as long"),
    ],
)
def test_says_which_line_is_wrong(written: str, message: str) -> None:
    found = ask(text=f"--role human_alice\n-c warehouse:2027-06-30\n{written}")
    (problem,) = found.problems
    assert problem.line == 4
    assert message in problem.message


def test_removes() -> None:
    found = ask(text="--role human_alice -r warehouse_marts:remove")
    assert found == CartChanges(
        changes=(leave(role=ALICE.name, parent=MARTS_READ),), problems=()
    )


def test_from_write_to_read() -> None:
    found = ask(
        text="--role staff -rw warehouse_raw:remove -r warehouse_raw:2027-06-30"
    )
    assert found == CartChanges(
        changes=(
            leave(role=STAFF.name, parent=RAW_WRITE),
            join(role=STAFF.name, parent=RAW_READ),
        ),
        problems=(),
    )


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("--role human_alice -r warehouse_raw:remove", "does not have"),
        ("--role human_bob2 -rw warehouse_raw:remove", f"through {STAFF.name}:"),
        ("--role human_new -r warehouse_raw:remove", "new role has nothing to remove"),
        ("--role human_alice -r nope:remove", "there is no schema nope"),
        ("--role human_alice -g staff:remove", "only an admin sets it"),
    ],
)
def test_what_cannot_be_removed(text: str, message: str) -> None:
    (problem,) = ask(text=text).problems
    assert message in problem.message


def test_a_wrong_date_is_only_said_once() -> None:
    assert ask(text="--role human_alice -r warehouse_raw:soon").problems == ()


@pytest.mark.parametrize(
    "in_cart",
    [
        replace(create(role=TEAM, login=False), cluster="reports"),
        join(role=TEAM, parent=MARTS_READ),
    ],
)
def test_only_a_new_role_of_the_same_cluster_counts_from_the_cart(
    in_cart: Change,
) -> None:
    found = ask(
        text="--role human_alice -p team:2027-06-30", cart=(replace(in_cart, id=7),)
    )
    assert [(each.line, each.message) for each in found.problems] == [
        (2, "there is no role team")
    ]


def test_what_is_wrong_in_the_cart_is_not_said_of_the_text() -> None:
    """It is shown in the cart."""
    wrong = replace(join(role=ALICE.name, parent=RAW_READ), until=NOW, id=1)
    found = ask(text="--role staff -r warehouse_marts:2027-06-30", cart=(wrong,))
    assert found.problems == ()


def test_the_rest_of_a_role_is_read_after_something_wrong() -> None:
    found = ask(
        text="--role human_alice\n-r warehouse_raw:soon\n-r nope:2027-06-30\n"
        "-r warehouse_raw2:remove\n-c warehouse:2027-06-30"
    )
    assert [each.parent for each in found.changes] == [WAREHOUSE_CREATE]
    assert [each.line for each in found.problems] == [4, 5]


def test_problems_come_in_the_order_of_the_text() -> None:
    """Also the ones that the rules find, which are checked last."""
    found = ask(
        text="--role human_alice\n-r warehouse_raw:2026-01-01\n-c nope:2027-06-30"
    )
    assert [each.line for each in found.problems] == [3, 4]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("--role human_alice -r nope:2027-06-30", "there is no schema nope"),
        (
            "--role human_alice -r warehouse_raw",
            "schema warehouse_raw needs an end date, such as :2027-06-30",
        ),
        (
            "--role human_new -r warehouse_raw:remove",
            "a new role has nothing to remove",
        ),
        (
            "--role human_alice -r warehouse_raw:remove",
            f"{ALICE.name} does not have {RAW_READ}",
        ),
        (
            "--role human_bob2 -rw warehouse_raw:remove",
            f"{BOB.name} has {RAW_WRITE} through {STAFF.name}: remove that",
        ),
        (
            "--role human_alice --connection-limit 5",
            "-L (--connection-limit) cannot be asked for in a request: "
            "only an admin sets it",
        ),
    ],
)
def test_the_whole_message(text: str, message: str) -> None:
    (problem,) = ask(text=text).problems
    assert problem.message == message


def test_long_flags_ask_for_the_same() -> None:
    assert ask(
        text="--role human_bob --read-write warehouse_raw:2027-06-30 "
        "--create warehouse:2027-06-30 --parent staff:2027-06-30"
    ) == ask(
        text="--role human_bob -rw warehouse_raw:2027-06-30 "
        "-c warehouse:2027-06-30 -p staff:2027-06-30"
    )


def test_nothing_without_an_end_gets_into_the_cart() -> None:
    for role in ("human_alice", "human_new"):
        found = ask(text=f"--role {role} -r warehouse_raw")
        assert [each for each in found.changes if each.kind is ChangeKind.JOIN] == []


def test_creating_catalogs_can_be_written_by_who_has_it() -> None:
    eva = Role(name=name(short="human_eva"), login=True, create_catalog=True)
    assert ask(text="--role human_eva -c *", declared=(eva,)) == CartChanges(
        changes=(), problems=()
    )


def test_every_role_that_it_comes_through_is_named() -> None:
    crew = replace(STAFF, name=name(short="crew"))
    eva = replace(
        BOB,
        name=name(short="human_eva"),
        member_of=(crew.name, STAFF.name),
        member_until={crew.name: JUNE_ENDS, STAFF.name: JUNE_ENDS},
    )
    (problem,) = ask(
        text="--role human_eva -rw warehouse_raw:remove", declared=(crew, eva)
    ).problems
    assert f"through {crew.name}, {STAFF.name}: remove that" in problem.message
