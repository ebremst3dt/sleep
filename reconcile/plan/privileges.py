from __future__ import annotations
from postgres.catalog import Catalog, CatalogGrant
from postgres.grants import SequenceGrant, TableGrant
from postgres.role import RoleName
from postgres.schema import SchemaGrant, SchemaGrants
from reconcile.change import (
    GrantPrivileges,
    PrivilegeTarget,
    RevokePrivileges,
    TargetKind,
)
from reconcile.plan.compare import (
    GranteePrivileges,
    compare_privileges,
    held_privileges_of,
)
from reconcile.state import ClusterState, DefaultPrivilegesKey


def table_creators(grants: SchemaGrants, state: ClusterState) -> list[str]:
    """The roles whose default privileges in the schema are planned: those declared
    as table creators and those that have default privileges there already."""
    existing_creators = {
        key.creator
        for key in (
            *state.default_table_grants,
            *state.default_sequence_grants,
        )
        if key.schema == grants.schema
    }
    return sorted(existing_creators | set(grants.table_creators))


def plan_catalog(
    catalog: Catalog, state: ClusterState
) -> list[GrantPrivileges | RevokePrivileges]:
    """The grants and revokes for the catalog and its declared schemas. Nothing for a
    catalog other than the connected one, or for a schema that does not exist yet:
    Plan.make warns about those."""
    if catalog.name != state.catalog:
        return []
    changes: list[GrantPrivileges | RevokePrivileges] = []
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

    for grants in catalog.schema_grants:
        if grants.schema not in state.schemas:
            continue
        changes += plan_schema(grants, state)
        changes += plan_tables(grants, state)
        changes += plan_sequences(grants, state)
        for creator in table_creators(grants, state):
            changes += plan_default_privileges(grants, creator, state)
    return changes


def plan_schema(
    grants: SchemaGrants, state: ClusterState
) -> list[GrantPrivileges | RevokePrivileges]:
    changes: list[GrantPrivileges | RevokePrivileges] = []
    schema = grants.schema
    target = PrivilegeTarget(TargetKind.SCHEMA, schema)
    difference = compare_privileges(
        target,
        wanted_privileges=[
            GranteePrivileges(g.grantee, g.privileges) for g in grants.schema_grants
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
    grants: SchemaGrants, state: ClusterState
) -> list[GrantPrivileges | RevokePrivileges]:
    changes: list[GrantPrivileges | RevokePrivileges] = []
    schema = grants.schema
    target = PrivilegeTarget(TargetKind.TABLES, schema)
    difference = compare_privileges(
        target,
        wanted_privileges=[
            GranteePrivileges(g.grantee, g.privileges) for g in grants.table_grants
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
    grants: SchemaGrants, state: ClusterState
) -> list[GrantPrivileges | RevokePrivileges]:
    changes: list[GrantPrivileges | RevokePrivileges] = []
    schema = grants.schema
    target = PrivilegeTarget(TargetKind.SEQUENCES, schema)
    difference = compare_privileges(
        target,
        wanted_privileges=[
            GranteePrivileges(g.grantee, g.privileges) for g in grants.sequence_grants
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
    grants: SchemaGrants, creator: str, state: ClusterState
) -> list[GrantPrivileges | RevokePrivileges]:
    """For the tables and sequences that creator creates in the schema from now
    on. A creator that is no longer declared as one has nothing wanted, so what it
    still gives is taken back."""
    schema = grants.schema
    # As it was read: it may be a name this library would not create.
    creator_name = RoleName(creator)
    key = DefaultPrivilegesKey(schema, creator_name)
    changes: list[GrantPrivileges | RevokePrivileges] = []
    is_creator = creator in grants.table_creators

    on_tables = state.default_table_grants.get(key, ())
    tables = PrivilegeTarget(TargetKind.TABLES, schema, creator_name)
    table_difference = compare_privileges(
        tables,
        wanted_privileges=[
            GranteePrivileges(g.grantee, g.privileges)
            for g in grants.table_grants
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
            for g in grants.sequence_grants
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
