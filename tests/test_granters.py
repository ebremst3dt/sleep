"""Who may decide about the members of a role: the rule that stands between a granter and
more access than they were given."""

from __future__ import annotations
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import pytest
from gui.server.granters import Granter, Granting, granting
from gui.server.people import OwnRole
from gui.server.requests import Change, ChangeKind
from shared.postgres.role import Role, RoleName

NOW = datetime(2027, 1, 1, tzinfo=UTC)
TEAM, OTHER, LEAD = RoleName("team"), RoleName("other"), RoleName("lead")
DANA, DANA_TOO = RoleName("human_dana"), RoleName("human_dana_too")
EVA = RoleName("human_eva")
ROLES = (
    Role(name=TEAM),
    Role(name=OTHER),
    Role(name=LEAD),
    Role(name=DANA, login=True, member_of=(LEAD,)),
    Role(name=DANA_TOO, login=True),
    Role(name=EVA, login=True),
)
OWN = (OwnRole(cluster="local", role=DANA), OwnRole(cluster="local", role=DANA_TOO))
GRANTER = Granter(
    cluster="local", granter=DANA, role=TEAM, until=NOW + timedelta(days=1)
)


def may(
    *granters: Granter,
    own: tuple[OwnRole, ...] = OWN,
    roles: tuple[Role, ...] = ROLES,
    admin: bool = False,
) -> Granting:
    return granting(
        admin=admin, own=own, granters=granters, cluster="local", roles=roles, now=NOW
    )


def join(member: RoleName, role: RoleName = TEAM) -> Change:
    return Change(
        kind=ChangeKind.JOIN, role=member, parent=role, until=NOW + timedelta(days=1)
    )


def leave(member: RoleName, role: RoleName = TEAM) -> Change:
    return Change(kind=ChangeKind.LEAVE, role=member, parent=role)


def test_granter_adds_and_removes_others() -> None:
    assert may(GRANTER).refusal(change=join(member=EVA)) is None
    assert may(GRANTER).refusal(change=leave(member=EVA)) is None


@pytest.mark.parametrize("member", [DANA, DANA_TOO])
def test_granter_cannot_add_any_role_of_their_own(member: RoleName) -> None:
    assert may(GRANTER).refusal(change=join(member=member)) is not None


def test_granter_cannot_add_a_role_that_they_are_a_member_of() -> None:
    """Also when it can log in, which a parent role usually cannot."""
    lead = replace(ROLES[2], login=True)
    roles = (*ROLES[:2], lead, *ROLES[3:])
    assert may(GRANTER, roles=roles).refusal(change=join(member=LEAD)) is not None


def test_granter_can_remove_themselves() -> None:
    assert may(GRANTER).refusal(change=leave(member=DANA)) is None


def test_granter_cannot_decide_about_a_role_that_cannot_log_in() -> None:
    for change in (join(member=OTHER), leave(member=OTHER)):
        assert may(GRANTER).refusal(change=change) is not None


def test_granter_decides_about_no_other_role() -> None:
    for change in (join(member=EVA, role=OTHER), leave(member=EVA, role=OTHER)):
        assert may(GRANTER).refusal(change=change) is not None


def test_granter_cannot_decide_about_a_new_role() -> None:
    create = Change(kind=ChangeKind.CREATE, role=RoleName("human_new"), login=True)
    assert may(GRANTER).refusal(change=create) is not None
    assert may(GRANTER).refusal(change=join(member=RoleName("human_new"))) is not None


def test_member_of_the_role_is_not_its_granter() -> None:
    roles = (*ROLES[:3], replace(ROLES[3], member_of=(TEAM,)), *ROLES[4:])
    assert may(roles=roles).refusal(change=join(member=EVA)) is not None


def test_only_whoever_the_role_belongs_to_is_the_granter() -> None:
    for own in (
        (),
        (OwnRole(cluster="local", role=EVA),),
        (OwnRole(cluster="reports", role=DANA),),
    ):
        assert may(GRANTER, own=own).refusal(change=join(member=EVA)) is not None


def test_granter_in_another_cluster_is_none_here() -> None:
    other = replace(GRANTER, cluster="reports")
    assert may(other).refusal(change=join(member=EVA)) is not None


def test_granter_until_the_end_and_not_after() -> None:
    before = replace(GRANTER, until=NOW + timedelta(seconds=1))
    assert may(before).refusal(change=join(member=EVA)) is None
    for until in (NOW, NOW - timedelta(days=1)):
        ended = replace(GRANTER, until=until)
        assert may(ended).refusal(change=join(member=EVA)) is not None


def test_granter_whose_role_is_gone() -> None:
    roles = tuple(role for role in ROLES if role.name != DANA)
    assert may(GRANTER, roles=roles).refusal(change=join(member=EVA)) is not None


def test_admin_decides_everything() -> None:
    admin = may(own=(), admin=True)
    create = Change(kind=ChangeKind.CREATE, role=RoleName("human_new"), login=True)
    for change in (join(member=EVA), leave(member=OTHER), join(member=DANA), create):
        assert admin.refusal(change=change) is None
