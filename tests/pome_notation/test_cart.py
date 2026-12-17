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
    text: str, cart: tuple[Change, ...] = (), create_catalogs: bool = True
) -> CartChanges:
    (cluster,) = read(text=f"--cluster local\n{text}").clusters
    return find_cart_changes(
        cluster=cluster,
        cart=cart,
        declared=(*ACCESS, ALICE, STAFF, BOB),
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
    assert problem.message.startswith(f"{flag} cannot be asked for in a request")


def test_creating_catalogs_is_only_for_a_new_role() -> None:
    (problem,) = ask(text="--role human_alice -c *").problems
    assert problem.message.startswith("-c * for a role that exists cannot be asked")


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
        ("--role human_alice -g staff:remove", "-g cannot be asked for"),
    ],
)
def test_what_cannot_be_removed(text: str, message: str) -> None:
    (problem,) = ask(text=text).problems
    assert message in problem.message


def test_a_wrong_date_is_only_said_once() -> None:
    assert ask(text="--role human_alice -r warehouse_raw:soon").problems == ()
