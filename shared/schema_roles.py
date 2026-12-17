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

A schema is created by a member of the create role, such as a pipeline's
service account or a user, and it owns the schemas and tables it creates. A plan never
creates a schema. Grants on future
tables are default privileges of the roles that create them, so they only apply to
tables created by the schema's owner or a listed table creator.
"""

from __future__ import annotations
from collections.abc import Collection
from shared.postgres.catalog import CatalogGrant, CatalogPrivilege
from shared.postgres.grants import (
    SequenceGrant,
    SequencePrivilege,
    TableGrant,
    TablePrivilege,
)
from shared.postgres.role import Role, RoleName
from shared.postgres.schema import Schema, SchemaGrant, SchemaPrivilege
from shared.role_names import RoleNames, RoleType


def catalog_create_role(names: RoleNames, catalog: str) -> Role:
    return Role(name=names.catalog_create(catalog=catalog))


def catalog_create_grant(names: RoleNames, catalog: str) -> CatalogGrant:
    return CatalogGrant(
        privileges=frozenset({CatalogPrivilege.CREATE}),
        grantee=names.catalog_create(catalog=catalog),
    )


def schema_roles(names: RoleNames, catalog: str, schema: str) -> tuple[Role, Role]:
    read = names.schema(catalog=catalog, schema=schema, role_type=RoleType.READ)
    write = names.schema(catalog=catalog, schema=schema, role_type=RoleType.WRITE)
    return (Role(name=read), Role(name=write, member_of=(read,)))


def without_end(role: Role) -> list[RoleName]:
    """What the role is a member of with no end date, which the store does not save:
    every membership ends. Only a schema's write role is always in its read role."""
    write, read = f"_{RoleType.WRITE}", f"_{RoleType.READ}"
    always = role.name.removesuffix(write) + read if role.name.endswith(write) else None
    return [
        parent
        for parent in role.member_of
        if role.member_until.get(parent) is None and parent != always
    ]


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
    read = names.schema(catalog=catalog, schema=schema, role_type=RoleType.READ)
    write = names.schema(catalog=catalog, schema=schema, role_type=RoleType.WRITE)
    usage = frozenset({SchemaPrivilege.USAGE})
    select = frozenset({TablePrivilege.SELECT})
    table_write = {TablePrivilege.INSERT, TablePrivilege.UPDATE, TablePrivilege.DELETE}
    sequence_usage = frozenset({SequencePrivilege.USAGE})
    return Schema(
        name=schema,
        owner=owner,
        table_creators=tuple(table_creators),
        grants=(
            SchemaGrant(privileges=usage, grantee=read),
            *((SchemaGrant(privileges=usage, public=True),) if public_read else ()),
        ),
        table_grants=(
            TableGrant(privileges=select, grantee=read),
            *((TableGrant(privileges=select, public=True),) if public_read else ()),
            TableGrant(privileges=frozenset(table_write), grantee=write),
        ),
        sequence_grants=(SequenceGrant(privileges=sequence_usage, grantee=write),),
    )
