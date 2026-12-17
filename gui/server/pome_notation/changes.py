"""What a text in Pome notation changes, compared with what is declared now."""

from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from gui.server.audit import granter_differences
from gui.server.granters import Granter
from gui.server.people import OwnRole, Person
from gui.server.pome_notation.access import access_roles, plain_access_role
from gui.server.pome_notation.cluster import ClusterChange, ClusterDifference
from gui.server.pome_notation.parse import (
    Access,
    NotationProblem,
    ParsedCluster,
    ParsedRole,
    ParseNotationResult,
)
from gui.server.pome_notation.person import PersonChange, PersonDifference
from gui.server.pome_notation.platform import PomePlatform
from gui.server.reviews import (
    CATALOGS_NOT_ALLOWED,
    keep_fixed_attributes,
    late_end_problem,
)
from shared.postgres.role import Role, RoleName, effective_roles
from shared.schema_roles import without_end


@dataclass(frozen=True)
class Difference:
    """What an import or a restore would change now."""

    clusters: tuple[ClusterDifference, ...]
    people: tuple[PersonDifference, ...]
    granters: tuple[str, ...]  # one for each role that they decide the members of
    notes: tuple[str, ...]  # what is left out or stays as it is, and why
    problems: tuple[NotationProblem, ...]  # with any of these, nothing can be changed


@dataclass(frozen=True)
class GranterChange:
    """What to do with who the granters are."""

    before: tuple[Granter, ...]  # the ones that are no longer so
    after: tuple[Granter, ...]  # the ones that are new, or have another end


@dataclass(frozen=True)
class Changes:
    """Everything that an import or a restore does."""

    clusters: tuple[ClusterChange, ...]
    people: tuple[PersonChange, ...]
    granters: GranterChange
    notes: tuple[str, ...]
    problems: tuple[NotationProblem, ...]

    def outside(self, clusters: Collection[str]) -> Changes:
        """Without what is in these, where the roles could not be saved."""
        people = [change.outside(clusters=clusters) for change in self.people]
        return replace(
            self,
            clusters=tuple(
                each for each in self.clusters if each.cluster not in clusters
            ),
            people=tuple(
                each for each in people if {*each.roles} != {*each.person.roles}
            ),
            granters=GranterChange(
                before=tuple(
                    each
                    for each in self.granters.before
                    if each.cluster not in clusters
                ),
                after=tuple(
                    each for each in self.granters.after if each.cluster not in clusters
                ),
            ),
        )

    def difference(self, now: PomePlatform) -> Difference:
        return Difference(
            clusters=tuple(
                change.difference(now=now.roles_in(cluster=change.cluster) or ())
                for change in self.clusters
            ),
            people=tuple(change.difference() for change in self.people),
            granters=tuple(
                granter_differences(
                    before=self.granters.before, after=self.granters.after
                )
            ),
            notes=self.notes,
            problems=self.problems,
        )


def find_changes(
    parsed: ParseNotationResult,
    now: PomePlatform,
    restore: bool,
    create_catalogs: bool,
    latest_end: datetime,
) -> Changes:
    """Every role that is written becomes what it says. With restore, the other roles in
    the written clusters are deleted, and what does not fit any longer is left out with a
    note. Without it they are left alone, and what does not fit is a problem.

    The roles that give access to a schema or a catalog come with those, so they are
    never deleted. create_catalogs is Settings.catalogs_allowed, and latest_end
    is Settings.latest_end: with restore, what would end later ends then."""
    notes: list[str] = []
    problems = [*parsed.problems]
    clusters: list[ClusterChange] = []
    covered: set[str] = set()
    granters: set[Granter] = set()
    for cluster in parsed.clusters:
        current = now.roles_in(cluster=cluster.cluster)
        if current is None:
            if restore:
                notes.append(f"there is no cluster {cluster.cluster}: left out")
            else:
                message = f"there is no cluster {cluster.cluster}"
                problems.append(NotationProblem(line=cluster.line, message=message))
            continue
        covered.add(cluster.cluster)
        reader = _ClusterReader(
            current=current,
            current_granters=now.granters,
            restore=restore,
            create_catalogs=create_catalogs,
            latest_end=latest_end,
            notes=notes,
            problems=problems,
            granters=granters,
        )
        change = reader.change(cluster=cluster)
        if change.saved or change.deleted:
            clusters.append(change)
    if restore:
        for declared in now.clusters:
            if declared.cluster not in covered:
                notes.append(f"cluster {declared.cluster} is not in it: not changed")
    people = _people(parsed=parsed, now=now, covered=covered, restore=restore)
    in_order = tuple(sorted(problems, key=lambda problem: problem.line))
    changed = _granters(
        parsed=parsed, now=now, covered=covered, restore=restore, wanted=granters
    )
    return Changes(
        clusters=tuple(clusters),
        people=people,
        granters=changed,
        notes=tuple(notes),
        problems=in_order,
    )


def _granters(
    parsed: ParseNotationResult,
    now: PomePlatform,
    covered: Collection[str],
    restore: bool,
    wanted: Collection[Granter],
) -> GranterChange:
    named = {
        (cluster.cluster, each.role.name)
        for cluster in parsed.clusters
        for each in cluster.roles
    }
    replaced = {
        each
        for each in now.granters
        if each.cluster in covered
        and (restore or (each.cluster, each.granter) in named)
    }

    def in_order(granters: Collection[Granter]) -> tuple[Granter, ...]:
        return tuple(
            sorted(granters, key=lambda each: (each.cluster, each.granter, each.role))
        )

    return GranterChange(
        before=in_order(granters=replaced.difference(wanted)),
        after=in_order(granters={*wanted} - replaced),
    )


@dataclass(frozen=True)
class _ClusterReader:
    """Compares one cluster. Adds to notes, problems and granters."""

    current: tuple[Role, ...]
    current_granters: tuple[Granter, ...]
    restore: bool
    create_catalogs: bool
    latest_end: datetime
    notes: list[str]
    problems: list[NotationProblem]
    granters: set[Granter]  # the ones that are written

    def change(self, cluster: ParsedCluster) -> ClusterChange:
        from_schemas = access_roles(roles=self.current)
        before = {role.name: role for role in self.current}
        named = {each.role.name for each in cluster.roles}
        # After a restore there are no other roles than these.
        known = named | (from_schemas if self.restore else before.keys())
        wanted = [
            self._fitted(parsed=each, known=known, before=before)
            for each in cluster.roles
        ]
        for each in cluster.roles:
            for access in (*each.parents, *each.granter_of):
                if access.remove:
                    message = (
                        f"{access.what}:remove is only for a request: "
                        "leave it out here, and the role loses it"
                    )
                    self.problems.append(
                        NotationProblem(line=access.line, message=message)
                    )
        for each in cluster.roles:
            for access in each.granter_of:
                if access.role not in known:
                    why = f"there is no {access.what}"
                    self._does_not_fit(line=access.line, role=each.role.name, why=why)
                elif access.until is None:
                    self._needs_end(access=access)
                else:
                    granter = Granter(
                        cluster=cluster.cluster,
                        granter=each.role.name,
                        role=access.role,
                        until=access.until,
                    )
                    if granter not in self.current_granters:
                        until = self._not_too_late(
                            access=access, until=access.until, role=granter.granter
                        )
                        granter = replace(granter, until=until)
                    self.granters.add(granter)
        deleted: list[Role] = []
        if self.restore:
            for role in self.current:
                if role.name in named:
                    continue
                if role.name in from_schemas:
                    # One that is not written is as it was made.
                    wanted.append(plain_access_role(role=role))
                else:
                    deleted.append(role)
        after = before | {role.name: role for role in wanted}
        for each in cluster.roles:
            for parent in each.parents:
                if parent.role in after and each.role.name in effective_roles(
                    name=parent.role, roles=after
                ):
                    message = f"{parent.what} is itself a member of this role"
                    self.problems.append(
                        NotationProblem(line=parent.line, message=message)
                    )
        saved = [
            role
            for role in wanted
            if not _same(wanted=role, current=before.get(role.name))
        ]
        return ClusterChange(
            cluster=cluster.cluster, saved=tuple(saved), deleted=tuple(deleted)
        )

    def _fitted(
        self,
        parsed: ParsedRole,
        known: Collection[RoleName],
        before: dict[RoleName, Role],
    ) -> Role:
        """The role with only what can be given to it now."""
        role = keep_fixed_attributes(edited=parsed.role, declared=self.current)
        name = role.name
        missing: set[RoleName] = set()
        for parent in parsed.parents:
            if parent.role not in known:
                missing.add(parent.role)
                self._does_not_fit(
                    line=parent.line, role=name, why=f"there is no {parent.what}"
                )
        current = before.get(name)
        endless = without_end(role=role)
        for parent in parsed.parents:
            if parent.role in endless and parent.role not in missing:
                self._needs_end(access=parent)
        ends = {
            parent.role: parent.until
            if current is not None
            and current.member_until.get(parent.role) == parent.until
            else self._not_too_late(access=parent, until=parent.until, role=name)
            for parent in parsed.parents
            if parent.until is not None and parent.role not in missing
        }
        had_it = current is not None and current.create_catalog
        if role.create_catalog and not self.create_catalogs and not had_it:
            self._does_not_fit(line=parsed.line, role=name, why=CATALOGS_NOT_ALLOWED)
            role = replace(role, create_catalog=False)
        return replace(
            role,
            member_of=tuple(each for each in role.member_of if each not in missing),
            member_until=ends,
        )

    def _not_too_late(
        self, access: Access, until: datetime, role: RoleName
    ) -> datetime:
        problem = late_end_problem(until=until, latest_end=self.latest_end)
        if problem is None:
            return until
        if self.restore:
            self.notes.append(f"{role}: {access.what}: {problem}: made shorter")
        else:
            self.problems.append(
                NotationProblem(line=access.line, message=f"{access.what}: {problem}")
            )
        return self.latest_end.astimezone(UTC)

    def _needs_end(self, access: Access) -> None:
        if access.wrong_end or access.remove:
            return  # that is said already
        message = f"{access.what} needs an end date, such as :2027-06-30"
        self.problems.append(NotationProblem(line=access.line, message=message))

    def _does_not_fit(self, line: int, role: RoleName, why: str) -> None:
        if self.restore:
            self.notes.append(f"{role}: {why}: left out")
        else:
            self.problems.append(NotationProblem(line=line, message=why))


def _same(wanted: Role, current: Role | None) -> bool:
    if current is None:
        return False
    in_order = tuple(sorted(current.member_of))
    return replace(wanted, member_of=tuple(sorted(wanted.member_of))) == replace(
        current, member_of=in_order, hashed_password=None
    )


def _people(
    parsed: ParseNotationResult,
    now: PomePlatform,
    covered: Collection[str],
    restore: bool,
) -> tuple[PersonChange, ...]:
    owners = {own: person.id for person in now.people for own in person.roles}
    if restore:
        owners = {
            own: person for own, person in owners.items() if own.cluster not in covered
        }
    for cluster in parsed.clusters:
        if cluster.cluster not in covered:
            continue
        for each in cluster.roles:
            own = OwnRole(cluster=cluster.cluster, role=each.role.name)
            owners.pop(own, None)
            if each.person is not None:
                owners[own] = each.person
    people = {person.id: person for person in now.people}
    for person_id in owners.values():
        # Until they log in, the id is the only name there is.
        people.setdefault(
            person_id,
            Person(
                id=person_id,
                name=person_id,
                first_login=None,
                last_login=None,
                roles=(),
            ),
        )
    found: list[PersonChange] = []
    for person in people.values():
        roles = [own for own, owner in owners.items() if owner == person.id]
        if {*roles} != {*person.roles}:
            in_order = sorted(roles, key=lambda own: (own.cluster, own.role))
            found.append(PersonChange(person=person, roles=tuple(in_order)))
    return tuple(sorted(found, key=lambda change: change.person.name.lower()))
