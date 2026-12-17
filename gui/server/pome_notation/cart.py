"""What a text in Pome notation asks for, as changes for the cart.

Unlike in an import, what a role has now and is not written stays, so that nobody asks to
lose something by leaving it out. To lose it, they write :remove.
"""

from __future__ import annotations
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from operator import attrgetter
from gui.server.pome_notation.parse import NotationProblem, ParsedCluster, ParsedRole
from gui.server.requests import Change, ChangeKind
from gui.server.reviews import RoleRules, with_impossible
from shared.postgres.role import Role, RoleName, effective_roles


@dataclass(frozen=True)
class CartChanges:
    """What a text asks for, or one cluster in it."""

    changes: tuple[Change, ...]  # without what the roles have already
    problems: tuple[NotationProblem, ...]  # with any, nothing is put in the cart


def find_cart_changes(
    cluster: ParsedCluster,
    cart: Collection[Change],
    declared: Collection[Role],
    rules: RoleRules,
    now: datetime,
) -> CartChanges:
    """declared is the roles in the cluster. The text can need what is in the cart, such
    as a new role, and goes before what the cart says of the same membership."""
    current = {role.name: role for role in declared}
    known = {
        *current,
        *(parsed.role.name for parsed in cluster.roles),
        *(
            change.role
            for change in cart
            if change.cluster == cluster.cluster and change.kind is ChangeKind.CREATE
        ),
    }
    problems: list[NotationProblem] = []
    changes: list[Change] = []
    lines: list[int] = []  # of each change
    for parsed in cluster.roles:
        role = current.get(parsed.role.name)
        problems += _cannot_be_asked_for(parsed=parsed, current=role)

        # A role that does not exist is asked for.
        if role is None:
            lines.append(parsed.line)
            changes.append(
                Change(
                    kind=ChangeKind.CREATE,
                    role=parsed.role.name,
                    login=parsed.role.login,
                    create_catalog=parsed.role.create_catalog,
                    cluster=cluster.cluster,
                )
            )

        # So is what it gets, but for what it has until the same day.
        for access in parsed.parents:
            if access.wrong_end:
                continue  # the parser has said so
            if access.role not in known:
                message = f"there is no {access.what}"
                problems.append(NotationProblem(line=access.line, message=message))
                continue
            if access.remove:
                problem = _removal_problem(parent=access.role, role=role, roles=current)
                if problem is not None:
                    problems.append(NotationProblem(line=access.line, message=problem))
                    continue
                lines.append(access.line)
                changes.append(
                    Change(
                        kind=ChangeKind.LEAVE,
                        role=parsed.role.name,
                        parent=access.role,
                        cluster=cluster.cluster,
                    )
                )
                continue
            if access.until is None:
                message = f"{access.what} needs an end date, such as :2027-06-30"
                problems.append(NotationProblem(line=access.line, message=message))
                continue
            if role is not None and role.member_until.get(access.role) == access.until:
                continue
            lines.append(access.line)
            changes.append(
                Change(
                    kind=ChangeKind.JOIN,
                    role=parsed.role.name,
                    parent=access.role,
                    until=access.until,
                    cluster=cluster.cluster,
                )
            )

    # The same rules as for what is put in the cart from a form. The ones in the cart have
    # ids above 0, so these get the others.
    memberships = {(change.role, change.parent) for change in changes}
    checked = with_impossible(
        rules=rules,
        changes=(
            *(
                each
                for each in cart
                if each.cluster == cluster.cluster
                and (each.role, each.parent) not in memberships
            ),
            *(replace(change, id=-at) for at, change in enumerate(changes)),
        ),
        declared=declared,
        now=now,
    )
    problems += [
        NotationProblem(line=lines[-change.id], message=change.impossible)
        for change in checked
        if change.id <= 0 and change.impossible
    ]
    return CartChanges(
        changes=tuple(changes),
        problems=tuple(sorted(problems, key=attrgetter("line"))),
    )


def _removal_problem(
    parent: RoleName, role: Role | None, roles: Mapping[RoleName, Role]
) -> str | None:
    """Why the role cannot lose the parent, or None. It can have it through another one,
    and then that is the one to lose."""
    if role is None:
        return "a new role has nothing to remove"
    if parent in role.member_of:
        return None
    through = [
        each
        for each in role.member_of
        if parent in effective_roles(name=each, roles=roles)
    ]
    if through:
        return f"{role.name} has {parent} through {', '.join(through)}: remove that"
    return f"{role.name} does not have {parent}"


def _cannot_be_asked_for(
    parsed: ParsedRole, current: Role | None
) -> list[NotationProblem]:
    """What only an admin sets. What is written as it is already is no problem."""
    wanted, role = parsed.role, current or Role(name=parsed.role.name)
    found: list[str] = []
    if parsed.person is not None:
        found.append("--id")
    if wanted.connection_limit not in (None, role.connection_limit):
        found.append("-L (--connection-limit)")
    if wanted.valid_until not in (None, role.valid_until):
        found.append("--password-exp")
    if wanted.comment not in (None, role.comment):
        found.append("--comment")
    if parsed.granter_of:
        found.append("-g (--granter)")
    if current is not None and wanted.create_catalog and not current.create_catalog:
        found.append("-c * (--create *) for a role that exists")
    return [
        NotationProblem(
            line=parsed.line,
            message=f"{flag} cannot be asked for in a request: only an admin sets it",
        )
        for flag in found
    ]
