from __future__ import annotations
from dataclasses import dataclass
from postgres.catalog import CatalogPrivilege
from postgres.grants import SequencePrivilege, TablePrivilege
from postgres.schema import SchemaPrivilege


@dataclass(frozen=True)
class ExistingRole:
    """One row of pg_roles, with the parts of pg_authid and pg_shdepend that
    reconciling needs."""

    superuser: bool  # rolsuper
    inherit: bool  # rolinherit
    create_role: bool  # rolcreaterole
    create_catalog: bool  # rolcreatedb
    login: bool  # rolcanlogin
    replication: bool  # rolreplication
    bypass_rls: bool  # rolbypassrls
    connection_limit: int  # rolconnlimit, where -1 means no limit
    # rolvaliduntil as seconds since 1970. None = never: NULL or 'infinity'.
    valid_until: float | None
    # rolpassword from pg_authid. None = no password, or it could not be read.
    password: str | None
    owns_objects: bool  # pg_shdepend says it owns something, in any catalog
    # pg_shdepend says it holds privileges in a catalog other than the connected one.
    used_in_other_catalogs: bool


@dataclass(frozen=True)
class ExistingGrant[P]:
    """One aclitem of an access control list such as relacl: a privilege someone
    has, and what it is on."""

    grantee: str | None  # the role that has the privilege. None = PUBLIC.
    privilege: P  # the privilege, such as TablePrivilege.SELECT
    # nspname of the schema it is on or in. None = it is on the catalog.
    schema_name: str | None = None
    # relname of the table or sequence it is on. None = it is not on a single one.
    relation_name: str | None = None
    # defaclrole, for default privileges: the role whose future tables or sequences
    # it applies to. None = it is not a default privilege.
    creator: str | None = None


@dataclass(frozen=True)
class ClusterState:
    """What one environment's roles, and their privileges in the connected catalog,
    were at the moment they were read.

    Only roles whose name starts with the role prefix and the environment are read,
    with the memberships and privileges they hold, and the privileges PUBLIC holds.
    Of every other role only the name is read.

    The privileges an owner has on what it owns are left out: they come with
    ownership and are not grants to add or take back.
    """

    # No PostgreSQL equivalent: what the role names of the environment that was read
    # start with, such as zzz_dev_.
    prefix: str
    roles: dict[str, ExistingRole]  # pg_roles, by rolname: the environment's roles
    # rolname of every role outside the environment, to tell whether a role that a
    # declaration points at exists.
    other_roles: frozenset[str]
    # Only a superuser can read pg_authid. When False, every password is None.
    passwords_readable: bool
    # (member, role) pairs from pg_auth_members that give a member in the environment
    # the role's access. Pairs that only carry the ADMIN option are left out.
    memberships: frozenset[tuple[str, str]]
    catalog: str  # current_database(): the catalog the privileges below belong to
    catalog_privileges: frozenset[ExistingGrant[CatalogPrivilege]]  # datacl
    schemas: frozenset[str]  # nspname of every schema in the catalog
    schema_privileges: frozenset[ExistingGrant[SchemaPrivilege]]  # nspacl
    # (schema, name) of every table and view outside the system schemas: what
    # GRANT ... ON ALL TABLES IN SCHEMA covers.
    tables: frozenset[tuple[str, str]]
    # (schema, name) of every sequence outside the system schemas: what
    # GRANT ... ON ALL SEQUENCES IN SCHEMA covers.
    sequences: frozenset[tuple[str, str]]
    table_privileges: frozenset[ExistingGrant[TablePrivilege]]  # relacl of tables
    # relacl of sequences.
    sequence_privileges: frozenset[ExistingGrant[SequencePrivilege]]
    # pg_default_acl for tables.
    default_table_privileges: frozenset[ExistingGrant[TablePrivilege]]
    # pg_default_acl for sequences.
    default_sequence_privileges: frozenset[ExistingGrant[SequencePrivilege]]
