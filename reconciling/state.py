from __future__ import annotations
from dataclasses import dataclass
from postgres.catalog import CatalogGrant
from postgres.grants import SequenceGrant, TableGrant
from postgres.role import Role, RoleName
from postgres.schema import SchemaGrant


@dataclass(frozen=True, order=True)
class RelationName:
    """What tells one row of pg_class from another: a table, view or sequence is
    named by its schema and its own name."""

    schema: str  # nspname of the schema it is in
    name: str  # relname


@dataclass(frozen=True, order=True)
class DefaultPrivilegesKey:
    """What tells one row of pg_default_acl from another, for one kind of object:
    ALTER DEFAULT PRIVILEGES FOR ROLE creator IN SCHEMA schema."""

    schema: str  # nspname of the schema it applies in
    # defaclrole: the role whose future tables or sequences get the privileges. Any
    # role, also one outside the environment.
    creator: RoleName


@dataclass(frozen=True)
class ClusterState:
    """What the roles of one cluster and environment were at the moment they were read.

    Only roles whose name starts with the prefix of role_names.RoleNames, and
    passes require_role_name, are read, with their memberships and what they own. Of
    every other role only the name is read.
    """

    # No PostgreSQL equivalent: what the role names of the environment that was read
    # start with, such as slp_local_dev_.
    prefix: str
    # Where the cluster was reached: the host of the connection, or the directory of
    # its socket, and the port the cluster listens on.
    host: str
    port: int
    # pg_roles, by rolname: the environment's roles. member_of is filled from
    # pg_auth_members, without the memberships that only carry the ADMIN option.
    roles: dict[RoleName, Role]
    # pg_shdepend: what each role owns, in any catalog, as its type and its name with
    # the schema, such as "table raw.orders". What it owns in another catalog is only
    # "objects in catalog X". A role that owns nothing is not in here.
    owned_objects: dict[RoleName, tuple[str, ...]]
    # The part of owned_objects that is in the connected catalog.
    owned_in_catalog: dict[RoleName, tuple[str, ...]]
    # pg_shdepend, by rolname: the catalogs, the connected one too, that each role owns
    # something or holds a privilege in. Not for a privilege on a catalog itself.
    catalogs_used: dict[RoleName, frozenset[str]]
    # rolname of every other role, to tell whether a role that a declaration points
    # at exists: those outside the environment, and those in it whose name does
    # not pass require_role_name.
    other_roles: frozenset[str]
    # current_database(): the catalog it was read in, which owned_objects and
    # owned_in_catalog depend on.
    catalog: str


@dataclass(frozen=True)
class CatalogState:
    """What there was in one catalog at the moment it was read, and the privileges that
    the roles of one environment had there: those of a ClusterState, and PUBLIC.

    The privileges an owner has on what it owns are left out: they come with
    ownership and are not grants to add or take back.
    """

    # No PostgreSQL equivalent: what the role names of the environment that was read
    # start with, such as slp_local_dev_.
    prefix: str
    # Where the cluster was reached: the same as in ClusterState.
    host: str
    port: int
    catalog: str  # current_database(): the catalog that was read
    # A grant below is what one grantee holds on one object: the object is the key
    # it is stored under, and the grant has every privilege the grantee holds on it.
    # Whether a privilege may be granted on (WITH GRANT OPTION) is not read.
    catalog_grants: tuple[CatalogGrant, ...]  # datacl of the catalog
    schemas: frozenset[str]  # nspname of every schema in the catalog
    schema_grants: dict[str, tuple[SchemaGrant, ...]]  # nspacl, by schema
    # Every table and view outside the system schemas: what
    # GRANT ... ON ALL TABLES IN SCHEMA covers.
    tables: frozenset[RelationName]
    # Every sequence outside the system schemas: what
    # GRANT ... ON ALL SEQUENCES IN SCHEMA covers.
    sequences: frozenset[RelationName]
    # relacl of each table. Here a TableGrant is on that one table, not on all
    # tables in the schema. A table nobody holds anything on has no entry.
    table_grants: dict[RelationName, tuple[TableGrant, ...]]
    # relacl of each sequence, in the same way.
    sequence_grants: dict[RelationName, tuple[SequenceGrant, ...]]
    # pg_default_acl for tables: what the tables that the creator creates in the
    # schema get from then on.
    default_table_grants: dict[DefaultPrivilegesKey, tuple[TableGrant, ...]]
    # pg_default_acl for sequences, in the same way.
    default_sequence_grants: dict[DefaultPrivilegesKey, tuple[SequenceGrant, ...]]
