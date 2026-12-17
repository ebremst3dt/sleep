"""What is to become different for one person in Pome notation: which roles are theirs."""

from __future__ import annotations
from collections.abc import Collection
from dataclasses import dataclass, replace
from gui.server.audit import PersonTied
from gui.server.people import OwnRole, Person


@dataclass(frozen=True)
class PersonDifference:
    """Which roles a person gets or loses."""

    name: str  # Person.name
    lines: tuple[str, ...]  # one for each role


@dataclass(frozen=True)
class PersonChange:
    """What to do with whose the roles are."""

    person: Person  # as they are now. Without a login if they are new.
    roles: tuple[OwnRole, ...]  # what is to be theirs

    def outside(self, clusters: Collection[str]) -> PersonChange:
        """Without what is in these: there they keep the roles they have."""
        kept = (own for own in self.person.roles if own.cluster in clusters)
        changed = (own for own in self.roles if own.cluster not in clusters)
        return replace(self, roles=(*changed, *kept))

    def difference(self) -> PersonDifference:
        tied = PersonTied(before=self.person, roles=self.roles)
        return PersonDifference(name=self.person.name, lines=tuple(tied.details))
