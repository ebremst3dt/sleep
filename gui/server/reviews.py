"""What a change may ask for, and what it does to the declared roles when it is
approved."""

from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from gui.server.requests import Change, ChangeKind, ChangeStatus
from shared.postgres.role import Role, RoleName, effective_roles
from shared.role_names import RoleNames

UNDECIDED = (ChangeStatus.PENDING, ChangeStatus.APPROVING)
CATALOGS_NOT_ALLOWED = "roles that can create catalogs are turned off in this app"


class ChangeError(ValueError):
    """The change does not fit the declared roles, or not any more."""


@dataclass(frozen=True)
class RoleRules:
    """What a change can ask for in the cluster."""

    names: RoleNames
    create_catalogs: bool  # CREATEDB: see Settings.catalogs_allowed
    latest_end: datetime  # for access: see Settings.latest_end


def keep_fixed_attributes(edited: Role, declared: Collection[Role]) -> Role:
    """The edited role, with what the GUI does not edit as it is declared now. A new role
    has the defaults."""
    before = next(
        (role for role in declared if role.name == edited.name), Role(name=edited.name)
    )
    return replace(
        edited,
        superuser=before.superuser,
        inherit=before.inherit,
        create_role=before.create_role,
        replication=before.replication,
        bypass_rls=before.bypass_rls,
        config=before.config,
    )


def changed_roles(
    rules: RoleRules,
    changes: Collection[Change],
    declared: Collection[Role],
    now: datetime,
) -> list[Role]:
    """The roles that the changes make different, as they are to be saved. Raises
    ChangeError unless every change would do something. Only one whose approval was
    interrupted can be in place already, and then it does nothing."""
    before = {role.name: role for role in declared}
    after = dict(before)
    for change in _in_order(changes=changes):
        _change_role(rules=rules, change=change, roles=after, now=now)
    return [role for name, role in after.items() if role != before.get(name)]


def with_impossible(
    rules: RoleRules,
    changes: Collection[Change],
    declared: Collection[Role],
    now: datetime,
) -> tuple[Change, ...]:
    """Says of each undecided change in the cluster why approving it now would fail, if
    it would. The changes in other clusters are left as they are."""
    roles = {role.name: role for role in declared}
    reasons: dict[int, str] = {}
    for change in _in_order(changes=changes):
        if change.cluster == rules.names.cluster and change.status in UNDECIDED:
            try:
                _change_role(rules=rules, change=change, roles=roles, now=now)
            except ChangeError as error:
                reasons[change.id] = str(error)
    return tuple(
        replace(change, impossible=reasons.get(change.id, change.impossible))
        for change in changes
    )


def late_end_problem(until: datetime, latest_end: datetime) -> str | None:
    """Why access cannot last until then, or None. See Settings.latest_end."""
    if until <= latest_end:
        return None
    last_day = latest_end.date() - timedelta(days=1)
    return f"the last day can be {last_day} at the latest"


def _in_order(changes: Collection[Change]) -> list[Change]:
    """New roles first, because the other changes can be about them. Leaving goes before
    joining, because two roles can swap which one is a member of the other."""
    order = (ChangeKind.CREATE, ChangeKind.LEAVE, ChangeKind.JOIN)
    return sorted(changes, key=lambda change: order.index(change.kind))


def _lasts_as_long(role: Role, parent: RoleName, until: datetime) -> bool:
    """Whether the role is a member of parent already, until then or later."""
    if parent not in role.member_of:
        return False
    current = role.member_until.get(parent)
    return current is None or current >= until


def _change_role(
    rules: RoleRules, change: Change, roles: dict[RoleName, Role], now: datetime
) -> None:
    role = roles.get(change.role)
    interrupted = change.status is ChangeStatus.APPROVING  # so it may be in place
    if change.kind is ChangeKind.CREATE:
        login, create_catalog = bool(change.login), bool(change.create_catalog)
        if role is None:
            problem = rules.names.problem(name=change.role, login=login)
            if problem is not None:
                raise ChangeError(problem)
            if create_catalog and not rules.create_catalogs:
                raise ChangeError(CATALOGS_NOT_ALLOWED)
            roles[change.role] = Role(
                name=change.role, login=login, create_catalog=create_catalog
            )
        elif not interrupted:
            raise ChangeError(f"role {change.role} already exists")
        elif (role.login, role.create_catalog) != (login, create_catalog):
            raise ChangeError(f"role {change.role} already exists, and is another kind")
        return
    parent = change.parent
    if parent is None:
        raise ChangeError(f"the change to {change.role} does not say which role")
    if role is None:
        raise ChangeError(f"role {change.role} does not exist")
    if change.kind is ChangeKind.LEAVE:
        if parent not in role.member_of and not interrupted:
            raise ChangeError(f"{change.role} is not a member of {parent}")
        roles[change.role] = replace(
            role,
            member_of=tuple(name for name in role.member_of if name != parent),
            member_until={
                name: until
                for name, until in role.member_until.items()
                if name != parent
            },
        )
        return
    if parent not in roles:
        raise ChangeError(f"role {parent} does not exist")
    if change.until is None or change.until.tzinfo is None:
        raise ChangeError(f"say until when {change.role} is to have {parent}")
    if change.until <= now:
        raise ChangeError(f"the end date of {parent} for {change.role} has passed")
    if change.role in effective_roles(name=parent, roles=roles):
        raise ChangeError(f"{parent} is itself a member of {change.role}")
    if _lasts_as_long(role=role, parent=parent, until=change.until):
        if interrupted:
            return
        raise ChangeError(
            f"{change.role} is already a member of {parent}, for at least as long"
        )
    problem = late_end_problem(until=change.until, latest_end=rules.latest_end)
    if problem is not None:
        raise ChangeError(f"{parent} for {change.role}: {problem}")
    roles[change.role] = replace(
        role,
        member_of=(*(name for name in role.member_of if name != parent), parent),
        member_until={**role.member_until, parent: change.until},
    )
