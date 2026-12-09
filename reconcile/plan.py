from __future__ import annotations
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from graphlib import TopologicalSorter
import logging
from typing import Concatenate
from psycopg import sql
from postgres.catalog import Catalog, CatalogGrant
from postgres.cluster import Cluster
from postgres.grants import SequenceGrant, TableGrant
from postgres.role import Role, RoleName
from postgres.schema import SchemaGrant, SchemaGrants
from role_names import RoleNames
from reconcile.state import ClusterState, ExistingRole, ExistingGrant

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Step:
    """No PostgreSQL equivalent: one change to make, as the statements that make it
    and a description of it for a person to read."""

    description: str
    statements: tuple[sql.Composed, ...]


@dataclass(frozen=True)
class Plan:
    """No PostgreSQL equivalent: the steps that take the cluster from the state that
    was read to what is declared, in the order they have to run."""

    steps: tuple[Step, ...]
    warnings: tuple[str, ...]

    def __str__(self) -> str:
        lines = [
            f"{number}. {step.description}"
            for number, step in enumerate(self.steps, start=1)
        ]
        if not lines:
            lines = ["Nothing to do."]
        lines += [f"Warning: {warning}" for warning in self.warnings]
        return "\n".join(lines)


@dataclass
class _Draft:
    """The plan while it is being put together, one list per kind of step so they
    can be ordered at the end: additions first, removals last."""

    remove: bool
    creates: list[Step] = field(default_factory=list)
    alters: list[Step] = field(default_factory=list)
    memberships: list[Step] = field(default_factory=list)
    grants: list[Step] = field(default_factory=list)
    revokes: list[Step] = field(default_factory=list)
    membership_revokes: list[Step] = field(default_factory=list)
    drops: list[Step] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def warn(self, message: str, stacklevel: int = 2) -> None:
        """Keeps the warning for the plan and logs it. stacklevel says whose line the
        log shows: 2 is the caller's."""
        self.warnings.append(message)
        logger.warning(message, stacklevel=stacklevel)

    def error(self, message: str) -> None:
        """Keeps the reason the plan cannot work and logs it, with the caller's
        line."""
        self.errors.append(message)
        logger.error(message, stacklevel=2)

    def add_removal_step(self, steps: list[Step], step: Step, found: str) -> None:
        """Adds a step that removes something from the cluster, such as a drop or a
        revoke. When removing is off, only reports what was found."""
        if not self.remove:
            self.warn(f"{found}, which is not declared", stacklevel=3)
            return
        steps.append(step)


def make_plan(cluster: Cluster, state: ClusterState, remove: bool = True) -> Plan:
    """Compares what the cluster declares with the state that was read. Needs no
    connection.

    With remove, what is in the cluster under this environment's role prefix but not
    declared is taken away: roles are dropped, memberships and privileges revoked.
    Without it the plan only adds, and reports those as warnings.

    Raises if the plan could not work, such as a role that is a member of a role
    which is neither declared nor in the cluster, or a state that was read for
    another environment than the cluster's.
    """
    prefix = RoleNames(cluster.config).prefix
    if state.prefix != prefix:
        raise ValueError(
            f"the state was read for roles that start with {state.prefix!r}, "
            f"but the cluster declares roles that start with {prefix!r}"
        )
    logger.debug(
        "planning %d declared roles against %d roles in the cluster, remove=%s",
        len(cluster.roles),
        len(state.roles),
        remove,
    )
    draft = _Draft(remove=remove)
    # Keyed by plain str, because names read from the cluster are plain strings.
    declared: dict[str, Role] = {role.name: role for role in cluster.roles}
    _plan_roles(draft, cluster, declared, state)
    for catalog in cluster.catalogs:
        _plan_catalog(draft, catalog, declared, state)
    if draft.errors:
        raise ValueError("the plan cannot work: " + "; ".join(sorted(draft.errors)))
    plan = Plan(
        steps=(
            *draft.creates,
            *draft.alters,
            *draft.memberships,
            *draft.grants,
            *draft.revokes,
            *draft.membership_revokes,
            *draft.drops,
        ),
        warnings=tuple(draft.warnings),
    )
    for step in plan.steps:
        logger.debug("planned: %s", step.description)
    logger.info(
        "planned %d steps with %d warnings", len(plan.steps), len(plan.warnings)
    )
    return plan


def _exists(name: str, declared: dict[str, Role], state: ClusterState) -> bool:
    return name in declared or name in state.roles or name in state.other_roles


def _plan_roles(
    draft: _Draft, cluster: Cluster, declared: dict[str, Role], state: ClusterState
) -> None:
    for role in cluster.roles:
        for parent in role.member_of:
            if _exists(parent, declared, state):
                continue
            draft.error(
                f"{role.name} is a member of {parent}, which is neither declared "
                "nor in the cluster"
            )

    # Create or alter each declared role, a role after the roles it is a member of.
    order = TopologicalSorter(
        {
            role.name: [name for name in role.member_of if name in declared]
            for role in cluster.roles
        }
    ).static_order()
    for name in order:
        role = declared[name]
        existing = state.roles.get(name)
        if existing is None:
            members = f", a member of {', '.join(role.member_of)}"
            draft.creates.append(
                Step(
                    f"create role {name}{members if role.member_of else ''}",
                    tuple(role.create_statements()),
                )
            )
            continue
        changed = _changed_fields(role, existing, state.passwords_readable)
        if not changed:
            logger.debug("role %s exists and matches", name)
        if changed:
            labels = ", ".join(field.replace("_", " ") for field in changed)
            draft.alters.append(
                Step(f"alter role {name}: {labels}", (role.alter_statement(changed),))
            )
        for parent in role.member_of:
            if (name, parent) in state.memberships:
                logger.debug("%s is already a member of %s", name, parent)
                continue
            statement = sql.SQL("GRANT {} TO {};").format(
                sql.Identifier(parent), sql.Identifier(name)
            )
            draft.memberships.append(Step(f"add {name} to {parent}", (statement,)))
    if not state.passwords_readable and any(
        role.hashed_password is not None and role.name in state.roles
        for role in cluster.roles
    ):
        draft.warn(
            "this connection cannot read passwords, so the passwords of roles that "
            "already exist were not compared"
        )

    # Revoke the memberships that declared roles have and should not.
    for member, parent in sorted(state.memberships):
        if member not in declared or parent in declared[member].member_of:
            continue
        statement = sql.SQL("REVOKE {} FROM {};").format(
            sql.Identifier(parent), sql.Identifier(member)
        )
        draft.add_removal_step(
            draft.membership_revokes,
            Step(f"remove {member} from {parent}", (statement,)),
            f"{member} is a member of {parent}",
        )

    # Drop the roles that are in the cluster and not declared.
    for name, existing in sorted(state.roles.items()):
        if name in declared:
            continue
        if existing.owns_objects:
            draft.warn(
                f"role {name} is not declared, but owns objects, so it is not dropped"
            )
            continue
        if existing.used_in_other_catalogs:
            draft.warn(
                f"role {name} is not declared, but holds privileges in another "
                "catalog, so it is not dropped"
            )
            continue
        identifier = sql.Identifier(name)
        statements = (
            sql.SQL("DROP OWNED BY {};").format(identifier),
            sql.SQL("DROP ROLE {};").format(identifier),
        )
        draft.add_removal_step(
            draft.drops,
            Step(f"drop role {name}", statements),
            f"role {name} is in the cluster",
        )


def _changed_fields(
    role: Role, existing: ExistingRole, passwords_readable: bool
) -> list[str]:
    """The names of the Role fields whose value differs from the existing role."""
    wanted_until = None if role.valid_until is None else role.valid_until.timestamp()
    same_until = (wanted_until is None and existing.valid_until is None) or (
        wanted_until is not None
        and existing.valid_until is not None
        and abs(wanted_until - existing.valid_until) < 1
    )
    differs = {
        "superuser": role.superuser != existing.superuser,
        "inherit": role.inherit != existing.inherit,
        "create_role": role.create_role != existing.create_role,
        "create_catalog": role.create_catalog != existing.create_catalog,
        "login": role.login != existing.login,
        "replication": role.replication != existing.replication,
        "bypass_rls": role.bypass_rls != existing.bypass_rls,
        "connection_limit": role.postgres_connection_limit()
        != existing.connection_limit,
        "valid_until": not same_until,
        "hashed_password": passwords_readable
        and role.hashed_password is not None
        and role.hashed_password != existing.password,
    }
    return [name for name, changed in differs.items() if changed]


def _plan_catalog(
    draft: _Draft, catalog: Catalog, declared: dict[str, Role], state: ClusterState
) -> None:
    if catalog.name != state.catalog:
        if catalog.grants or catalog.schema_grants:
            draft.warn(
                f"the connection is to catalog {state.catalog}, so the grants in "
                f"catalog {catalog.name} were not planned"
            )
        return
    _plan_privileges(
        draft,
        where=f"catalog {catalog.name}",
        wanted=[(g.grantee, g.privileges) for g in catalog.grants],
        held_everywhere=_by_grantee(state.catalog_privileges),
        held_anywhere=_by_grantee(state.catalog_privileges),
        make_grant=CatalogGrant,
        grant_statement=CatalogGrant.grant_statement,
        revoke_statement=CatalogGrant.revoke_statement,
        on=(catalog.name,),
    )
    for grants in catalog.schema_grants:
        if grants.schema not in state.schemas:
            draft.warn(
                f"schema {grants.schema} does not exist yet, so its grants were not "
                "planned"
            )
            continue
        _plan_schema(draft, grants, declared, state)


def _plan_schema(
    draft: _Draft, grants: SchemaGrants, declared: dict[str, Role], state: ClusterState
) -> None:
    schema = grants.schema
    held = _by_grantee(
        grant for grant in state.schema_privileges if grant.schema_name == schema
    )
    _plan_privileges(
        draft,
        where=f"schema {schema}",
        wanted=[(g.grantee, g.privileges) for g in grants.schema_grants],
        held_everywhere=held,
        held_anywhere=held,
        make_grant=SchemaGrant,
        grant_statement=SchemaGrant.grant_statement,
        revoke_statement=SchemaGrant.revoke_statement,
        on=(schema,),
    )
    tables = {name for in_schema, name in state.tables if in_schema == schema}
    on_every_table, on_any_table = _held_on_relations(
        schema, tables, state.table_privileges
    )
    _plan_privileges(
        draft,
        where=f"all tables in schema {schema}",
        wanted=[(g.grantee, g.privileges) for g in grants.table_grants],
        held_everywhere=on_every_table,
        held_anywhere=on_any_table,
        make_grant=TableGrant,
        grant_statement=TableGrant.grant_statement,
        revoke_statement=TableGrant.revoke_statement,
        on=(schema,),
        nothing_to_grant_on=not tables,
    )
    sequences = {name for in_schema, name in state.sequences if in_schema == schema}
    on_every_sequence, on_any_sequence = _held_on_relations(
        schema, sequences, state.sequence_privileges
    )
    _plan_privileges(
        draft,
        where=f"all sequences in schema {schema}",
        wanted=[(g.grantee, g.privileges) for g in grants.sequence_grants],
        held_everywhere=on_every_sequence,
        held_anywhere=on_any_sequence,
        make_grant=SequenceGrant,
        grant_statement=SequenceGrant.grant_statement,
        revoke_statement=SequenceGrant.revoke_statement,
        on=(schema,),
        nothing_to_grant_on=not sequences,
    )

    creators = {
        grant.creator
        for grant in (
            *state.default_table_privileges,
            *state.default_sequence_privileges,
        )
        if grant.schema_name == schema and grant.creator is not None
    } | set(grants.table_creators)
    for creator in sorted(creators):
        if not _exists(creator, declared, state):
            draft.error(
                f"{creator} is a table creator for schema {schema}, but is neither "
                "declared nor in the cluster"
            )
            continue
        try:
            creator_name = RoleName(creator)
        except ValueError:
            draft.warn(
                f"the default privileges of {creator} in schema {schema} were not "
                "planned, because its name cannot be written by this library"
            )
            continue
        is_creator = creator in grants.table_creators
        held_on_tables = _by_grantee(
            grant
            for grant in state.default_table_privileges
            if grant.creator == creator and grant.schema_name == schema
        )
        _plan_privileges(
            draft,
            where=f"tables that {creator} creates in schema {schema}",
            wanted=[
                (g.grantee, g.privileges) for g in grants.table_grants if is_creator
            ],
            held_everywhere=held_on_tables,
            held_anywhere=held_on_tables,
            make_grant=TableGrant,
            grant_statement=TableGrant.default_privileges_statement,
            revoke_statement=TableGrant.revoke_default_privileges_statement,
            on=(
                schema,
                creator_name,
            ),
        )
        held_on_sequences = _by_grantee(
            grant
            for grant in state.default_sequence_privileges
            if grant.creator == creator and grant.schema_name == schema
        )
        _plan_privileges(
            draft,
            where=f"sequences that {creator} creates in schema {schema}",
            wanted=[
                (g.grantee, g.privileges) for g in grants.sequence_grants if is_creator
            ],
            held_everywhere=held_on_sequences,
            held_anywhere=held_on_sequences,
            make_grant=SequenceGrant,
            grant_statement=SequenceGrant.default_privileges_statement,
            revoke_statement=SequenceGrant.revoke_default_privileges_statement,
            on=(
                schema,
                creator_name,
            ),
        )


def _held_on_relations[P: StrEnum](
    schema: str, names: set[str], grants: frozenset[ExistingGrant[P]]
) -> tuple[dict[str | None, set[P]], dict[str | None, set[P]]]:
    """What each grantee holds on every one of the schema's named relations, and
    what it holds on at least one of them."""
    per_relation: dict[str, list[ExistingGrant[P]]] = {name: [] for name in names}
    for grant in grants:
        if grant.schema_name == schema and grant.relation_name in per_relation:
            per_relation[grant.relation_name].append(grant)
    on_each = [_by_grantee(held) for held in per_relation.values()]
    on_any: dict[str | None, set[P]] = {}
    for held in on_each:
        for grantee, privileges in held.items():
            on_any.setdefault(grantee, set()).update(privileges)
    on_every = {
        grantee: {
            privilege
            for privilege in privileges
            if all(privilege in held.get(grantee, set()) for held in on_each)
        }
        for grantee, privileges in on_any.items()
    }
    return on_every, on_any


def _plan_privileges[P: StrEnum, G](
    draft: _Draft,
    where: str,
    wanted: Sequence[tuple[RoleName | None, frozenset[P]]],
    held_everywhere: dict[str | None, set[P]],
    held_anywhere: dict[str | None, set[P]],
    make_grant: Callable[[frozenset[P], RoleName | None, bool], G],
    grant_statement: Callable[Concatenate[G, ...], sql.Composed],
    revoke_statement: Callable[Concatenate[G, ...], sql.Composed],
    on: tuple[object, ...],
    nothing_to_grant_on: bool = False,
) -> None:
    """Plans one kind of privilege on one thing: grants what is wanted and not held,
    and takes back what a role of the environment holds and is not wanted.

    make_grant is the class of the grant, such as TableGrant. grant_statement and
    revoke_statement are the methods of it that write the statement, and on is what
    they are called with, such as the schema.

    PUBLIC is granted to when that is declared, but never revoked from.
    """
    wanted_by_grantee: dict[str | None, set[P]] = {}
    for grantee, privileges in wanted:
        wanted_by_grantee.setdefault(grantee, set()).update(privileges)
        held = held_everywhere.get(grantee, set())
        missing = privileges - held
        who = "PUBLIC" if grantee is None else grantee
        if not missing:
            logger.debug("%s already has what is declared on %s", who, where)
        if missing and nothing_to_grant_on:
            logger.debug("there are no %s yet, so nothing to grant to %s", where, who)
        if missing and not nothing_to_grant_on:
            names = ", ".join(sorted(missing))
            draft.grants.append(
                Step(
                    f"grant {names} on {where} to {who}",
                    (
                        grant_statement(
                            make_grant(missing, grantee, grantee is None), *on
                        ),
                    ),
                )
            )
    for grantee in sorted(name for name in held_anywhere if name is not None):
        extra = frozenset(held_anywhere[grantee]) - wanted_by_grantee.get(
            grantee, set()
        )
        if not extra:
            logger.debug("%s has nothing undeclared on %s", grantee, where)
            continue
        names = ", ".join(sorted(extra))
        found = f"{grantee} has {names} on {where}"
        try:
            statement = revoke_statement(
                make_grant(extra, RoleName(grantee), False), *on
            )
        except ValueError:
            draft.warn(
                f"{found}, which is not declared, and its name cannot be written by "
                "this library"
            )
            continue
        draft.add_removal_step(
            draft.revokes,
            Step(f"revoke {names} on {where} from {grantee}", (statement,)),
            found,
        )


def _by_grantee[P: StrEnum](
    grants: Iterable[ExistingGrant[P]],
) -> dict[str | None, set[P]]:
    result: dict[str | None, set[P]] = {}
    for grant in grants:
        result.setdefault(grant.grantee, set()).add(grant.privilege)
    return result
