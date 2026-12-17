from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum
from psycopg import sql
from postgres.catalog import CatalogGrant
from postgres.grants import SequenceGrant, TableGrant
from postgres.role import Role, RoleAttribute, RoleName
from postgres.schema import Schema, SchemaGrant

# No PostgreSQL equivalent: any of the grants a plan can give or take back.
type PrivilegeGrant = CatalogGrant | SchemaGrant | TableGrant | SequenceGrant


class TargetKind(StrEnum):
    """No PostgreSQL equivalent: the kinds of object this library plans privileges
    on. PostgreSQL has more, such as functions and types."""

    CATALOG = "catalog"  # ON DATABASE
    SCHEMA = "schema"  # ON SCHEMA
    # ON ALL TABLES IN SCHEMA, or ON TABLES in ALTER DEFAULT PRIVILEGES
    TABLES = "tables"
    # ON ALL SEQUENCES IN SCHEMA, or ON SEQUENCES in ALTER DEFAULT PRIVILEGES
    SEQUENCES = "sequences"


@dataclass(frozen=True)
class PrivilegeTarget:
    """The part after ON in GRANT and REVOKE: what the privileges are on. As text it
    reads 'all tables in schema marts'."""

    kind: TargetKind  # the object type after ON
    name: str  # datname for a catalog, nspname of the schema for the other kinds
    # FOR ROLE in ALTER DEFAULT PRIVILEGES: the target is what this role creates in
    # the schema from now on. None = what is in the schema already.
    creator: RoleName | None = None

    def __post_init__(self) -> None:
        relations = (TargetKind.TABLES, TargetKind.SEQUENCES)
        if self.creator is not None and self.kind not in relations:
            raise ValueError("only tables and sequences have default privileges")

    def __str__(self) -> str:
        if self.kind in (TargetKind.CATALOG, TargetKind.SCHEMA):
            return f"{self.kind} {self.name}"
        if self.creator is None:
            return f"all {self.kind} in schema {self.name}"
        return f"{self.kind} that {self.creator} creates in schema {self.name}"


_TARGET_KIND: dict[type[object], TargetKind] = {
    CatalogGrant: TargetKind.CATALOG,
    SchemaGrant: TargetKind.SCHEMA,
    TableGrant: TargetKind.TABLES,
    SequenceGrant: TargetKind.SEQUENCES,
}


@dataclass(frozen=True)
class CreateRole:
    """CREATE ROLE, with the ALTER ROLE ... SET and COMMENT ON ROLE the role asks
    for. Its memberships are set by IN ROLE in the same statement."""

    role: Role  # the role as it is declared

    @property
    def description(self) -> str:
        if not self.role.member_of:
            return f"create role {self.role.name}"
        members = ", ".join(self.role.member_of)
        return f"create role {self.role.name}, a member of {members}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        return tuple(self.role.create_statements())


@dataclass(frozen=True)
class AlterRole:
    """ALTER ROLE ... WITH, for a role that exists.

    A stored password can only be read by a superuser, so it is never compared: a
    role that declares a password gets it set again by every plan.
    """

    role: Role  # the role as it is declared
    # The options after WITH: the attributes that differ, and the password when one
    # is declared. Only these are set.
    changed_attributes: tuple[RoleAttribute, ...]

    @property
    def description(self) -> str:
        labels = [
            "password (set on every run)"
            if attribute is RoleAttribute.HASHED_PASSWORD
            else attribute.replace("_", " ")
            for attribute in self.changed_attributes
        ]
        return f"alter role {self.role.name}: {', '.join(labels)}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        return (self.role.alter_statement(attributes=self.changed_attributes),)


@dataclass(frozen=True)
class CommentOnRole:
    """COMMENT ON ROLE, for a role that exists with another comment than declared.
    Only planned when the config says to compare comments."""

    role: Role  # the role as it is declared

    @property
    def description(self) -> str:
        return f"comment on role {self.role.name}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        return (self.role.comment_statement(),)


@dataclass(frozen=True)
class SetRoleSettings:
    """ALTER ROLE ... SET, for a role that exists and lacks a declared setting or has
    another value for it. Only planned when the config says to compare settings."""

    role: Role  # the role as it is declared
    names: tuple[str, ...]  # the configuration parameters after SET

    @property
    def description(self) -> str:
        return f"set {', '.join(self.names)} for role {self.role.name}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        return tuple(self.role.setting_statements(names=self.names))


@dataclass(frozen=True)
class AddMembership:
    """GRANT role TO role, for a role that exists and lacks the membership."""

    member: RoleName  # the role after TO: it gets what parent has
    parent: RoleName  # the role after GRANT

    @property
    def description(self) -> str:
        return f"add {self.member} to {self.parent}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        return (
            sql.SQL("GRANT {} TO {};").format(
                sql.Identifier(self.parent), sql.Identifier(self.member)
            ),
        )


@dataclass(frozen=True)
class _PrivilegeChange:
    """No PostgreSQL equivalent: what GrantPrivileges and RevokePrivileges share."""

    grant: PrivilegeGrant  # the privileges and who they are for
    target: PrivilegeTarget  # what they are on

    def __post_init__(self) -> None:
        wanted_kind = _TARGET_KIND[type(self.grant)]
        if self.target.kind != wanted_kind:
            raise ValueError(
                f"a {type(self.grant).__name__} is on {wanted_kind}, "
                f"not on {self.target.kind}"
            )

    @property
    def privilege_names(self) -> str:
        return ", ".join(sorted(self.grant.privileges))


@dataclass(frozen=True)
class GrantPrivileges(_PrivilegeChange):
    """GRANT ... ON, or for a target with a creator ALTER DEFAULT PRIVILEGES ...
    GRANT."""

    @property
    def description(self) -> str:
        grantee = "PUBLIC" if self.grant.grantee is None else self.grant.grantee
        return f"grant {self.privilege_names} on {self.target} to {grantee}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        grant, target = self.grant, self.target
        if isinstance(grant, TableGrant | SequenceGrant) and target.creator is not None:
            return (
                grant.default_privileges_statement(
                    schema=target.name, creator=target.creator
                ),
            )
        return (grant.grant_statement(target.name),)


@dataclass(frozen=True)
class RevokePrivileges(_PrivilegeChange):
    """REVOKE ... ON, or for a target with a creator ALTER DEFAULT PRIVILEGES ...
    REVOKE."""

    @property
    def description(self) -> str:
        return (
            f"revoke {self.privilege_names} on {self.target} from {self.grant.grantee}"
        )

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        grant, target = self.grant, self.target
        if isinstance(grant, TableGrant | SequenceGrant) and target.creator is not None:
            return (
                grant.revoke_default_privileges_statement(
                    schema=target.name, creator=target.creator
                ),
            )
        return (grant.revoke_statement(target.name),)


@dataclass(frozen=True)
class CreateSchema:
    """CREATE SCHEMA, with the COMMENT ON SCHEMA the schema asks for. Its grants are
    changes of their own. Runs while connected to the schema's catalog."""

    schema: Schema  # the schema as it is declared

    @property
    def description(self) -> str:
        if self.schema.owner is None:
            return f"create schema {self.schema.name}"
        return f"create schema {self.schema.name}, owned by {self.schema.owner}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        if self.schema.comment is None:
            return (self.schema.create_statement(),)
        return (self.schema.create_statement(), self.schema.comment_statement())


@dataclass(frozen=True)
class RemoveMembership:
    """REVOKE role FROM role, for a membership a declared role has and should not, and
    for every membership of an undeclared role."""

    # Plain strings: both names are as they were read from the cluster.
    member: str  # the role after FROM
    parent: str  # the role after REVOKE

    @property
    def description(self) -> str:
        return f"remove {self.member} from {self.parent}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        return (
            sql.SQL("REVOKE {} FROM {};").format(
                sql.Identifier(self.parent), sql.Identifier(self.member)
            ),
        )


@dataclass(frozen=True)
class LockOutRole:
    """ALTER ROLE ... NOLOGIN, for a role that is not declared: nobody can connect as it
    from then on, also when it cannot be dropped."""

    name: str  # rolname, as it was read from the cluster

    @property
    def description(self) -> str:
        return f"lock role {self.name}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        return (sql.SQL("ALTER ROLE {} NOLOGIN;").format(sql.Identifier(self.name)),)


@dataclass(frozen=True)
class TakeBackPrivileges:
    """DROP OWNED BY, for a role that is not declared and owns nothing: it loses every
    privilege it holds in the connected catalog, so that it can be dropped."""

    name: str  # rolname, as it was read from the cluster

    @property
    def description(self) -> str:
        return f"take back every privilege from {self.name}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        return (sql.SQL("DROP OWNED BY {};").format(sql.Identifier(self.name)),)


@dataclass(frozen=True)
class DropRole:
    """DROP OWNED BY, which takes back the privileges the role holds in this
    catalog, then DROP ROLE."""

    name: str  # rolname, as it was read from the cluster

    @property
    def description(self) -> str:
        return f"drop role {self.name}"

    @property
    def statements(self) -> tuple[sql.Composed, ...]:
        identifier = sql.Identifier(self.name)
        return (
            sql.SQL("DROP OWNED BY {};").format(identifier),
            sql.SQL("DROP ROLE {};").format(identifier),
        )


# No PostgreSQL equivalent: a change to the cluster's roles and memberships, in a ClusterRolePlan.
type ClusterRoleChange = (
    CreateRole
    | AlterRole
    | CommentOnRole
    | SetRoleSettings
    | AddMembership
    | LockOutRole
    | RemoveMembership
)

# No PostgreSQL equivalent: a change in one catalog, in a CatalogPlan.
type CatalogChange = (
    CreateSchema | GrantPrivileges | RevokePrivileges | TakeBackPrivileges
)

# No PostgreSQL equivalent: any one change a plan can hold.
type Change = ClusterRoleChange | CatalogChange | DropRole
