from __future__ import annotations
from postgres.catalog import Catalog, CatalogGrant
from postgres.grants import SequenceGrant, TableGrant
from postgres.role import RoleName
from postgres.schema import Schema, SchemaGrant
from reconciling.change import (
    CreateSchema,
    GrantPrivileges,
    PrivilegeTarget,
    RevokePrivileges,
    TargetKind,
)
from reconciling.planning.compare import (
    GranteePrivileges,
    compare_privileges,
    held_privileges_of,
)
from reconciling.state import CatalogState, DefaultPrivilegesKey


def table_creators(declared: Schema, catalog_state: CatalogState) -> list[str]:
    """The roles whose default privileges in the schema are planned: those declared
    as table creators and those that have default privileges there already."""
    existing_creators = {
        key.creator
        for key in (
            *catalog_state.default_table_grants,
            *catalog_state.default_sequence_grants,
        )
        if key.schema == declared.name
    }
    return sorted(existing_creators | set(declared.creators()))


def plan_privileges(
    catalog: Catalog, catalog_state: CatalogState, create_schemas: bool
) -> list[CreateSchema | GrantPrivileges | RevokePrivileges]:
    """The grants and revokes for the catalog, which must be the connected one, and its
    declared schemas.

    A declared schema that does not exist yet is created, with its grants, when
    create_schemas is set. Otherwise nothing is planned for it, and CatalogPlan
    warns about it."""
    changes: list[CreateSchema | GrantPrivileges | RevokePrivileges] = []
    target = PrivilegeTarget(kind=TargetKind.CATALOG, name=catalog.name)
    difference = compare_privileges(
        target=target,
        wanted_privileges=[
            GranteePrivileges(grantee=g.grantee, privileges=g.privileges)
            for g in catalog.grants
        ],
        held_privileges=[held_privileges_of(grants=catalog_state.catalog_grants)],
    )
    for missing in difference.to_grant:
        grant = CatalogGrant(
            privileges=missing.privileges,
            grantee=missing.grantee,
            public=missing.grantee is None,
        )
        changes.append(GrantPrivileges(grant=grant, target=target))
    for unwanted in difference.to_revoke:
        grant = CatalogGrant(privileges=unwanted.privileges, grantee=unwanted.grantee)
        changes.append(RevokePrivileges(grant=grant, target=target))

    for declared in catalog.schemas:
        if declared.name not in catalog_state.schemas:
            if not create_schemas:
                continue
            # Nothing is held on a schema that does not exist, so everything
            # declared for it is granted below.
            changes.append(CreateSchema(schema=declared))
        changes += plan_schema(declared=declared, catalog_state=catalog_state)
        changes += plan_tables(declared=declared, catalog_state=catalog_state)
        changes += plan_sequences(declared=declared, catalog_state=catalog_state)
        for creator in table_creators(declared=declared, catalog_state=catalog_state):
            changes += plan_default_privileges(
                declared=declared, creator=creator, catalog_state=catalog_state
            )
    return changes


def plan_schema(
    declared: Schema, catalog_state: CatalogState
) -> list[GrantPrivileges | RevokePrivileges]:
    changes: list[GrantPrivileges | RevokePrivileges] = []
    schema = declared.name
    target = PrivilegeTarget(kind=TargetKind.SCHEMA, name=schema)
    difference = compare_privileges(
        target=target,
        wanted_privileges=[
            GranteePrivileges(grantee=g.grantee, privileges=g.privileges)
            for g in declared.grants
        ],
        held_privileges=[
            held_privileges_of(grants=catalog_state.schema_grants.get(schema, ()))
        ],
    )
    for missing in difference.to_grant:
        grant = SchemaGrant(
            privileges=missing.privileges,
            grantee=missing.grantee,
            public=missing.grantee is None,
        )
        changes.append(GrantPrivileges(grant=grant, target=target))
    for unwanted in difference.to_revoke:
        grant = SchemaGrant(privileges=unwanted.privileges, grantee=unwanted.grantee)
        changes.append(RevokePrivileges(grant=grant, target=target))
    return changes


def plan_tables(
    declared: Schema, catalog_state: CatalogState
) -> list[GrantPrivileges | RevokePrivileges]:
    changes: list[GrantPrivileges | RevokePrivileges] = []
    schema = declared.name
    target = PrivilegeTarget(kind=TargetKind.TABLES, name=schema)
    difference = compare_privileges(
        target=target,
        wanted_privileges=[
            GranteePrivileges(grantee=g.grantee, privileges=g.privileges)
            for g in declared.table_grants
        ],
        held_privileges=[
            held_privileges_of(grants=catalog_state.table_grants.get(table, ()))
            for table in sorted(catalog_state.tables)
            if table.schema == schema
        ],
    )
    for missing in difference.to_grant:
        grant = TableGrant(
            privileges=missing.privileges,
            grantee=missing.grantee,
            public=missing.grantee is None,
        )
        changes.append(GrantPrivileges(grant=grant, target=target))
    for unwanted in difference.to_revoke:
        grant = TableGrant(privileges=unwanted.privileges, grantee=unwanted.grantee)
        changes.append(RevokePrivileges(grant=grant, target=target))
    return changes


def plan_sequences(
    declared: Schema, catalog_state: CatalogState
) -> list[GrantPrivileges | RevokePrivileges]:
    changes: list[GrantPrivileges | RevokePrivileges] = []
    schema = declared.name
    target = PrivilegeTarget(kind=TargetKind.SEQUENCES, name=schema)
    difference = compare_privileges(
        target=target,
        wanted_privileges=[
            GranteePrivileges(grantee=g.grantee, privileges=g.privileges)
            for g in declared.sequence_grants
        ],
        held_privileges=[
            held_privileges_of(grants=catalog_state.sequence_grants.get(sequence, ()))
            for sequence in sorted(catalog_state.sequences)
            if sequence.schema == schema
        ],
    )
    for missing in difference.to_grant:
        grant = SequenceGrant(
            privileges=missing.privileges,
            grantee=missing.grantee,
            public=missing.grantee is None,
        )
        changes.append(GrantPrivileges(grant=grant, target=target))
    for unwanted in difference.to_revoke:
        grant = SequenceGrant(privileges=unwanted.privileges, grantee=unwanted.grantee)
        changes.append(RevokePrivileges(grant=grant, target=target))
    return changes


def plan_default_privileges(
    declared: Schema, creator: str, catalog_state: CatalogState
) -> list[GrantPrivileges | RevokePrivileges]:
    """For the tables and sequences that creator creates in the schema from now
    on. A creator that is no longer declared as one has nothing wanted, so what it
    still gives is taken back."""
    schema = declared.name
    # As it was read: it may be a name this library would not create.
    creator_name = RoleName(creator)
    key = DefaultPrivilegesKey(schema=schema, creator=creator_name)
    changes: list[GrantPrivileges | RevokePrivileges] = []
    is_creator = creator in declared.creators()

    on_tables = catalog_state.default_table_grants.get(key, ())
    tables = PrivilegeTarget(kind=TargetKind.TABLES, name=schema, creator=creator_name)
    table_difference = compare_privileges(
        target=tables,
        wanted_privileges=[
            GranteePrivileges(grantee=g.grantee, privileges=g.privileges)
            for g in declared.table_grants
            if is_creator
        ],
        held_privileges=[held_privileges_of(grants=on_tables)],
    )
    for missing in table_difference.to_grant:
        grant = TableGrant(
            privileges=missing.privileges,
            grantee=missing.grantee,
            public=missing.grantee is None,
        )
        changes.append(GrantPrivileges(grant=grant, target=tables))
    for unwanted in table_difference.to_revoke:
        grant = TableGrant(privileges=unwanted.privileges, grantee=unwanted.grantee)
        changes.append(RevokePrivileges(grant=grant, target=tables))

    on_sequences = catalog_state.default_sequence_grants.get(key, ())
    sequences = PrivilegeTarget(
        kind=TargetKind.SEQUENCES, name=schema, creator=creator_name
    )
    sequence_difference = compare_privileges(
        target=sequences,
        wanted_privileges=[
            GranteePrivileges(grantee=g.grantee, privileges=g.privileges)
            for g in declared.sequence_grants
            if is_creator
        ],
        held_privileges=[held_privileges_of(grants=on_sequences)],
    )
    for missing in sequence_difference.to_grant:
        grant = SequenceGrant(
            privileges=missing.privileges,
            grantee=missing.grantee,
            public=missing.grantee is None,
        )
        changes.append(GrantPrivileges(grant=grant, target=sequences))
    for unwanted in sequence_difference.to_revoke:
        grant = SequenceGrant(privileges=unwanted.privileges, grantee=unwanted.grantee)
        changes.append(RevokePrivileges(grant=grant, target=sequences))
    return changes
