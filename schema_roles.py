"""The roles other roles are made members of to get access.

Every schema gets two:

    <prefix><catalog>_<schema>_read    USAGE on the schema, SELECT on its tables
    <prefix><catalog>_<schema>_write   member of read; INSERT, UPDATE, DELETE, sequence
                                       USAGE

Every catalog gets one:

    <prefix><catalog>_create           CREATE on the catalog, so members can create
                                       schemas

The names come from the RoleNames every function here takes first.

PostgreSQL has no read or write level of its own; these roles are where that idea
lives. Give a role access by putting one of them in its member_of.

A schema is usually created by a member of the create role, such as a pipeline's
service account or a user, and it owns the schemas and tables it creates. A plan only
creates a missing schema when the config's create_schemas is set. Grants on future
tables are default privileges of the roles that create them, so they only apply to
tables created by the schema's owner or a listed table creator.
"""

from __future__ import annotations
from collections.abc import Collection
from postgres.catalog import CatalogGrant, CatalogPrivilege
from postgres.grants import SequenceGrant, SequencePrivilege, TableGrant, TablePrivilege
from postgres.role import Role, RoleName
from postgres.schema import Schema, SchemaGrant, SchemaPrivilege
from role_names import RoleNames, RoleType


def catalog_create_role(names: RoleNames, catalog: str) -> Role:
    return Role(name=names.catalog_create(catalog))


def catalog_create_grant(names: RoleNames, catalog: str) -> CatalogGrant:
    return CatalogGrant(
        frozenset({CatalogPrivilege.CREATE}),
        grantee=names.catalog_create(catalog),
    )


def schema_roles(names: RoleNames, catalog: str, schema: str) -> tuple[Role, Role]:
    read = names.schema(catalog, schema, RoleType.READ)
    write = names.schema(catalog, schema, RoleType.WRITE)
    return (Role(name=read), Role(name=write, member_of=(read,)))


def read_write_schema(
    names: RoleNames,
    catalog: str,
    schema: str,
    owner: RoleName,
    table_creators: Collection[RoleName] = (),
    public_read: bool = False,
) -> Schema:
    """The schema with the grants its read and write roles get. The owner is the
    role that creates the schema and its tables, such as a pipeline's account.

    With public_read, every role that can connect to the catalog can read the
    schema, now and in future, and that cannot be taken back from one role alone."""
    read = names.schema(catalog, schema, RoleType.READ)
    write = names.schema(catalog, schema, RoleType.WRITE)
    usage = frozenset({SchemaPrivilege.USAGE})
    select = frozenset({TablePrivilege.SELECT})
    table_write = {TablePrivilege.INSERT, TablePrivilege.UPDATE, TablePrivilege.DELETE}
    sequence_usage = frozenset({SequencePrivilege.USAGE})
    return Schema(
        name=schema,
        owner=owner,
        table_creators=tuple(table_creators),
        grants=(
            SchemaGrant(usage, grantee=read),
            *((SchemaGrant(usage, public=True),) if public_read else ()),
        ),
        table_grants=(
            TableGrant(select, grantee=read),
            *((TableGrant(select, public=True),) if public_read else ()),
            TableGrant(frozenset(table_write), grantee=write),
        ),
        sequence_grants=(SequenceGrant(sequence_usage, grantee=write),),
    )
