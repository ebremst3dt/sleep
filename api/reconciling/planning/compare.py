from __future__ import annotations
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
import logging
from api.reconciling.writing.change import PrivilegeTarget
from shared.postgres.role import RoleName

logger = logging.getLogger(__name__)

# One access control list, such as relacl, by grantee: what each grantee holds on one
# object. A grantee of None is PUBLIC.
type HeldPrivileges[PrivilegeType: StrEnum] = dict[RoleName | None, set[PrivilegeType]]


@dataclass(frozen=True)
class GranteePrivileges[PrivilegeType: StrEnum]:
    """The middle and the end of GRANT ... TO: some privileges and who they are
    for, without what they are on."""

    grantee: RoleName | None  # the role after TO or FROM. None = PUBLIC.
    privileges: frozenset[PrivilegeType]  # the keywords between GRANT and ON


@dataclass(frozen=True)
class PrivilegeDifference[PrivilegeType: StrEnum]:
    """No PostgreSQL equivalent: what has to change on one target for the cluster to
    match what is declared."""

    to_grant: tuple[GranteePrivileges[PrivilegeType], ...]  # wanted and not held
    # Held and not wanted. Never PUBLIC, which is not revoked from.
    to_revoke: tuple[GranteePrivileges[PrivilegeType], ...]


class Grant[PrivilegeType: StrEnum](Protocol):
    """GRANT: what CatalogGrant, SchemaGrant, TableGrant and SequenceGrant have in
    common, so that one function can read any of them."""

    @property
    def grantee(self) -> RoleName | None: ...  # TO role. None = PUBLIC.

    @property
    def privileges(self) -> frozenset[PrivilegeType]: ...  # between GRANT and ON


def held_privileges_of[PrivilegeType: StrEnum](
    grants: Iterable[Grant[PrivilegeType]],
) -> HeldPrivileges[PrivilegeType]:
    held: HeldPrivileges[PrivilegeType] = {}
    for grant in grants:
        if grant.grantee not in held:
            held[grant.grantee] = set()
        held[grant.grantee].update(grant.privileges)
    return held


def compare_privileges[PrivilegeType: StrEnum](
    target: PrivilegeTarget,
    wanted_privileges: Sequence[GranteePrivileges[PrivilegeType]],
    held_privileges: Sequence[HeldPrivileges[PrivilegeType]],
) -> PrivilegeDifference[PrivilegeType]:
    """What to grant and what to revoke on one target.

    held_privileges is what each grantee holds today on each object of the
    target: one entry for a catalog or a schema, one per table for all tables in
    a schema. A wanted privilege is granted unless it is held on every object,
    and one that is not wanted is revoked when it is held on any. With no
    objects there is nothing to grant on.

    PUBLIC is granted to when that is declared, but never revoked from.
    """
    held_on_any: HeldPrivileges[PrivilegeType] = {}
    for on_object in held_privileges:
        for grantee, privileges in on_object.items():
            if grantee not in held_on_any:
                held_on_any[grantee] = set()
            held_on_any[grantee].update(privileges)
    held_on_all = {
        grantee: {
            privilege
            for privilege in privileges
            if all(
                privilege in on_object.get(grantee, set())
                for on_object in held_privileges
            )
        }
        for grantee, privileges in held_on_any.items()
    }

    to_grant: list[GranteePrivileges[PrivilegeType]] = []
    wanted_by_grantee: dict[RoleName | None, set[PrivilegeType]] = {}
    for wanted in wanted_privileges:
        grantee = wanted.grantee
        if grantee not in wanted_by_grantee:
            wanted_by_grantee[grantee] = set()
        wanted_by_grantee[grantee].update(wanted.privileges)
        not_held = wanted.privileges - held_on_all.get(grantee, set())
        who = "PUBLIC" if grantee is None else grantee
        if not not_held:
            logger.debug("%s already has what is declared on %s", who, target)
        elif not held_privileges:
            logger.debug("there are no %s yet, so nothing to grant to %s", target, who)
        else:
            to_grant.append(GranteePrivileges(grantee=grantee, privileges=not_held))

    to_revoke: list[GranteePrivileges[PrivilegeType]] = []
    for grantee in sorted(name for name in held_on_any if name is not None):
        not_wanted = frozenset(held_on_any[grantee]) - wanted_by_grantee.get(
            grantee, set()
        )
        if not not_wanted:
            logger.debug("%s has nothing undeclared on %s", grantee, target)
            continue
        to_revoke.append(GranteePrivileges(grantee=grantee, privileges=not_wanted))
    return PrivilegeDifference(to_grant=tuple(to_grant), to_revoke=tuple(to_revoke))
