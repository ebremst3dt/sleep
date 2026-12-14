from __future__ import annotations
from postgres.catalog import Catalog, CatalogGrant
from postgres.grants import SequenceGrant, TableGrant
from postgres.role import RoleName
from postgres.schema import Schema, SchemaGrant
from reconcile.change import (
    CreateSchema,
    GrantPrivileges,
    PrivilegeTarget,
    RevokePrivileges,
    TargetKind,
)
from reconcile.planning.compare import (
    GranteePrivileges,
    compare_privileges,
    held_privileges_of,
)
from reconcile.state import ClusterState, DefaultPrivilegesKey


def table_creators(declared: Schema, state: ClusterState) -> list[str]:
    """The roles whose default privileges in the schema are planned: those declared
    as table creators and those that have default privileges there already."""
    existing_creators = {
        key.creator
        for key in (
            *state.default_table_grants,
            *state.default_sequence_grants,
        )
        if key.schema == declared.name
    }
    return sorted(existing_creators | set(declared.creators()))


def plan_catalog(
    catalog: Catalog, state: ClusterState, create_schemas: bool
) -> list[CreateSchema | GrantPrivileges | RevokePrivileges]:
    """The grants and revokes for the catalog and its declared schemas. Nothing for a
    catalog other than the connected one: Plan.make warns about that.

    A declared schema that does not exist yet is created, with its grants, when
    create_schemas is set. Otherwise nothing is planned for it, and Plan.make warns
    about it."""
    if catalog.name != state.catalog:
        return []
    changes: list[CreateSchema | GrantPrivileges | RevokePrivileges] = []
    target = PrivilegeTarget(TargetKind.CATALOG, catalog.name)
    difference = compare_privileges(
        target,
        wanted_privileges=[
            GranteePrivileges(g.grantee, g.privileges) for g in catalog.grants
        ],
        held_privileges=[held_privileges_of(state.catalog_grants)],
    )
    for missing in difference.to_grant:
        grant = CatalogGrant(
            missing.privileges, missing.grantee, public=missing.grantee is None
        )
        changes.append(GrantPrivileges(grant, target))
    for unwanted in difference.to_revoke:
        grant = CatalogGrant(unwanted.privileges, unwanted.grantee)
        changes.append(RevokePrivileges(grant, target))

    for declared in catalog.schemas:
        if declared.name not in state.schemas:
            if not create_schemas:
                continue
            # Nothing is held on a schema that does not exist, so everything
            # declared for it is granted below.
            changes.append(CreateSchema(declared))
        changes += plan_schema(declared, state)
        changes += plan_tables(declared, state)
        changes += plan_sequences(declared, state)
        for creator in table_creators(declared, state):
            changes += plan_default_privileges(declared, creator, state)
    return changes


def plan_schema(
    declared: Schema, state: ClusterState
) -> list[GrantPrivileges | RevokePrivileges]:
    changes: list[GrantPrivileges | RevokePrivileges] = []
    schema = declared.name
    target = PrivilegeTarget(TargetKind.SCHEMA, schema)
    difference = compare_privileges(
        target,
        wanted_privileges=[
            GranteePrivileges(g.grantee, g.privileges) for g in declared.grants
        ],
        held_privileges=[held_privileges_of(state.schema_grants.get(schema, ()))],
    )
    for missing in difference.to_grant:
        grant = SchemaGrant(
            missing.privileges, missing.grantee, public=missing.grantee is None
        )
        changes.append(GrantPrivileges(grant, target))
    for unwanted in difference.to_revoke:
        grant = SchemaGrant(unwanted.privileges, unwanted.grantee)
        changes.append(RevokePrivileges(grant, target))
    return changes


def plan_tables(
    declared: Schema, state: ClusterState
) -> list[GrantPrivileges | RevokePrivileges]:
    changes: list[GrantPrivileges | RevokePrivileges] = []
    schema = declared.name
    target = PrivilegeTarget(TargetKind.TABLES, schema)
    difference = compare_privileges(
        target,
        wanted_privileges=[
            GranteePrivileges(g.grantee, g.privileges) for g in declared.table_grants
        ],
        held_privileges=[
            held_privileges_of(state.table_grants.get(table, ()))
            for table in sorted(state.tables)
            if table.schema == schema
        ],
    )
    for missing in difference.to_grant:
        grant = TableGrant(
            missing.privileges, missing.grantee, public=missing.grantee is None
        )
        changes.append(GrantPrivileges(grant, target))
    for unwanted in difference.to_revoke:
        grant = TableGrant(unwanted.privileges, unwanted.grantee)
        changes.append(RevokePrivileges(grant, target))
    return changes


def plan_sequences(
    declared: Schema, state: ClusterState
) -> list[GrantPrivileges | RevokePrivileges]:
    changes: list[GrantPrivileges | RevokePrivileges] = []
    schema = declared.name
    target = PrivilegeTarget(TargetKind.SEQUENCES, schema)
    difference = compare_privileges(
        target,
        wanted_privileges=[
            GranteePrivileges(g.grantee, g.privileges) for g in declared.sequence_grants
        ],
        held_privileges=[
            held_privileges_of(state.sequence_grants.get(sequence, ()))
            for sequence in sorted(state.sequences)
            if sequence.schema == schema
        ],
    )
    for missing in difference.to_grant:
        grant = SequenceGrant(
            missing.privileges, missing.grantee, public=missing.grantee is None
        )
        changes.append(GrantPrivileges(grant, target))
    for unwanted in difference.to_revoke:
        grant = SequenceGrant(unwanted.privileges, unwanted.grantee)
        changes.append(RevokePrivileges(grant, target))
    return changes


def plan_default_privileges(
    declared: Schema, creator: str, state: ClusterState
) -> list[GrantPrivileges | RevokePrivileges]:
    """For the tables and sequences that creator creates in the schema from now
    on. A creator that is no longer declared as one has nothing wanted, so what it
    still gives is taken back."""
    schema = declared.name
    # As it was read: it may be a name this library would not create.
    creator_name = RoleName(creator)
    key = DefaultPrivilegesKey(schema, creator_name)
    changes: list[GrantPrivileges | RevokePrivileges] = []
    is_creator = creator in declared.creators()

    on_tables = state.default_table_grants.get(key, ())
    tables = PrivilegeTarget(TargetKind.TABLES, schema, creator_name)
    table_difference = compare_privileges(
        tables,
        wanted_privileges=[
            GranteePrivileges(g.grantee, g.privileges)
            for g in declared.table_grants
            if is_creator
        ],
        held_privileges=[held_privileges_of(on_tables)],
    )
    for missing in table_difference.to_grant:
        grant = TableGrant(
            missing.privileges, missing.grantee, public=missing.grantee is None
        )
        changes.append(GrantPrivileges(grant, tables))
    for unwanted in table_difference.to_revoke:
        grant = TableGrant(unwanted.privileges, unwanted.grantee)
        changes.append(RevokePrivileges(grant, tables))

    on_sequences = state.default_sequence_grants.get(key, ())
    sequences = PrivilegeTarget(TargetKind.SEQUENCES, schema, creator_name)
    sequence_difference = compare_privileges(
        sequences,
        wanted_privileges=[
            GranteePrivileges(g.grantee, g.privileges)
            for g in declared.sequence_grants
            if is_creator
        ],
        held_privileges=[held_privileges_of(on_sequences)],
    )
    for missing in sequence_difference.to_grant:
        grant = SequenceGrant(
            missing.privileges, missing.grantee, public=missing.grantee is None
        )
        changes.append(GrantPrivileges(grant, sequences))
    for unwanted in sequence_difference.to_revoke:
        grant = SequenceGrant(unwanted.privileges, unwanted.grantee)
        changes.append(RevokePrivileges(grant, sequences))
    return changes
