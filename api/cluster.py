from __future__ import annotations
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from api.config import Config
from shared.postgres.catalog import Catalog
from shared.postgres.role import Role, RoleName, effective_roles, require_role_name
from shared.role_names import RoleNames
from shared.validation import LONGEST_CLUSTER, require_name_part, require_unique_names


@dataclass(frozen=True)
class Cluster:
    """What PostgreSQL also calls a cluster: one server instance with its roles and
    catalogs. Here it is only how to reach it: what should be in it is a
    ClusterDeclaration.

    This library does not create, start or manage clusters. It expects one that is
    already running.
    """

    # No PostgreSQL equivalent: the app's own name for the cluster. Part of the name of
    # every role in it: see shared.role_names.RoleNames.
    name: str
    # The connection URI of libpq, such as postgresql://user:password@host:5432, or the
    # same as host=... user=... . It can hold a password, so it is never shown.
    uri: str = field(repr=False)

    def __post_init__(self) -> None:
        require_name_part(kind="cluster name", part=self.name, longest=LONGEST_CLUSTER)
        try:
            _ = self.host, self.port
        except (psycopg.Error, KeyError, ValueError):
            raise ValueError(
                f"the URI of cluster {self.name!r} must be a connection string with "
                "one host and one port"
            ) from None

    @classmethod
    def at(cls, name: str, host: str, port: int) -> Cluster:
        """The user and password then come from the libpq environment variables."""
        return cls(name=name, uri=make_conninfo(host=host, port=port))

    @property
    def host(self) -> str:
        return str(conninfo_to_dict(self.uri)["host"])

    @property
    def port(self) -> int:
        return int(conninfo_to_dict(self.uri).get("port") or 5432)

    def connect(self, catalog: str) -> psycopg.Connection:
        """To this catalog, whatever the URI says. What the URI leaves out comes from
        the libpq environment variables."""
        return psycopg.connect(self.uri, dbname=catalog)


@dataclass(frozen=True)
class ClusterRoleDeclaration:
    """No PostgreSQL equivalent: the part of a ClusterDeclaration that is about roles,
    which checks it: see ClusterDeclaration.cluster_role_declaration."""

    cluster: str  # the Cluster's name, which is part of every role's name
    config: Config
    roles: tuple[Role, ...] = ()  # pg_roles

    @property
    def role_names(self) -> RoleNames:
        return RoleNames(config=self.config, cluster=self.cluster)

    def roles_in_creation_order(self) -> list[Role]:
        """A role comes after the roles it is a member of. A role that is only named
        as a parent, and is not one of this cluster's roles, is left out: it must
        exist already, for example a role that another cluster declaration makes."""
        by_name = {role.name: role for role in self.roles}
        order = TopologicalSorter(
            {
                role.name: [name for name in role.member_of if name in by_name]
                for role in self.roles
            }
        ).static_order()
        return [by_name[name] for name in order]


@dataclass(frozen=True)
class ClusterDeclaration:
    """No PostgreSQL equivalent: what should be in a cluster. Building one checks every
    rule, and needs no connection."""

    name: str  # the Cluster's name
    config: Config
    roles: tuple[Role, ...] = ()  # pg_roles
    catalogs: tuple[Catalog, ...] = ()  # pg_database
    # No PostgreSQL equivalent. For a role, the roles it may decide the members of
    # without getting their access itself: the application checks it and runs the
    # change as its own account. See grant_membership_statement.
    membership_admins: dict[RoleName, tuple[RoleName, ...]] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        require_name_part(kind="cluster name", part=self.name, longest=LONGEST_CLUSTER)
        require_unique_names(kind="role", names=(role.name for role in self.roles))
        require_unique_names(
            kind="catalog", names=(catalog.name for catalog in self.catalogs)
        )
        self._require_role_names()
        self._require_configured_names()
        self._require_no_public_grant()
        self._require_no_membership_cycle()
        self._require_declared_admins()
        self._require_no_admin_with_access()

    @property
    def cluster_role_declaration(self) -> ClusterRoleDeclaration:
        return ClusterRoleDeclaration(
            cluster=self.name, config=self.config, roles=self.roles
        )

    def _require_configured_names(self) -> None:
        role_names = self.cluster_role_declaration.role_names
        for role in self.roles:
            role_names.require(name=role.name, login=role.login)

    def _require_role_names(self) -> None:
        for role in self.roles:
            for name in (role.name, *role.member_of):
                require_role_name(name=name)

    def _require_no_public_grant(self) -> None:
        if self.config.allow_public:
            return
        for catalog in self.catalogs:
            catalog.require_no_public_grant()

    def _require_no_membership_cycle(self) -> None:
        try:
            TopologicalSorter(
                {role.name: role.member_of for role in self.roles}
            ).prepare()
        except CycleError as error:
            cycle = " -> ".join(error.args[1])
            raise ValueError(f"role membership is circular: {cycle}") from error

    def _require_declared_admins(self) -> None:
        for admin, administered in self.membership_admins.items():
            for name in (admin, *administered):
                require_role_name(name=name)
            self._get_role(name=admin)

    def _require_no_admin_with_access(self) -> None:
        """Also covers a role that is directly a member of a role it is an admin
        of."""
        for admin, administered in self.membership_admins.items():
            both = sorted(self.effective_roles(role=admin) & set(administered))
            if not both:
                continue
            raise ValueError(
                f"role {admin!r} is an admin of roles it also has the access "
                f"of: {', '.join(both)}"
            )

    def effective_roles(self, role: RoleName) -> frozenset[RoleName]:
        """See shared.postgres.role.effective_roles."""
        self._get_role(name=role)
        return effective_roles(
            name=role, roles={each.name: each for each in self.roles}
        )

    def grant_membership_statement(
        self, granter: RoleName, member: RoleName, role: RoleName
    ) -> sql.Composed:
        """The statement that makes member a member of role, if granter may decide
        that. Run it as the application's own account; the granter has no such power
        in PostgreSQL.

        Refused when the granter would get the role's access out of it: granting to
        itself or to a role it is a member of.
        """
        self._require_admin(granter=granter, role=role)
        if member in self.effective_roles(role=granter):
            raise ValueError(
                f"role {granter!r} cannot grant {role!r} to {member!r}: "
                "it would get the access itself"
            )
        return sql.SQL("GRANT {} TO {};").format(
            sql.Identifier(role), sql.Identifier(member)
        )

    def revoke_membership_statement(
        self, granter: RoleName, member: RoleName, role: RoleName
    ) -> sql.Composed:
        self._require_admin(granter=granter, role=role)
        return sql.SQL("REVOKE {} FROM {};").format(
            sql.Identifier(role), sql.Identifier(member)
        )

    def _require_admin(self, granter: RoleName, role: RoleName) -> None:
        self._get_role(name=granter)
        if role not in self.membership_admins.get(granter, ()):
            raise ValueError(f"role {granter!r} is not an admin of {role!r}")

    def _get_role(self, name: RoleName) -> Role:
        for role in self.roles:
            if role.name == name:
                return role
        raise ValueError(f"unknown role {name!r}")

    def create_role_statements(self) -> list[sql.Composed]:
        return [
            statement
            for role in self.cluster_role_declaration.roles_in_creation_order()
            for statement in role.create_statements()
        ]

    def create_catalog_statements(self) -> list[sql.Composed]:
        """Run these after the roles exist, on an autocommit connection."""
        return [
            statement
            for catalog in self.catalogs
            for statement in catalog.create_catalog_statements()
        ]

    def drop_catalog_statements(
        self, if_exists: bool = False, force: bool = False
    ) -> list[sql.Composed]:
        """Run these on an autocommit connection to a catalog not being dropped."""
        return [
            catalog.drop_catalog_statement(if_exists=if_exists, force=force)
            for catalog in self.catalogs
        ]
