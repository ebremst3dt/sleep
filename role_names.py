from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum
from config import Config
from postgres.role import RoleName, require_role_name, role_name_problem


class RoleType(StrEnum):
    """No PostgreSQL equivalent: the level a schema role stands for, used as the
    suffix of its name."""

    READ = "read"  # USAGE on the schema and SELECT on its tables
    WRITE = "write"  # read, plus INSERT, UPDATE, DELETE and sequence USAGE


@dataclass(frozen=True)
class RoleNames:
    """No PostgreSQL equivalent: builds the name of every role of one cluster:

    <platform_short_name>_<cluster>_<environment_slug><human_slug><name>

    with the service_account_slug for a program, and neither for a role that cannot log
    in."""

    config: Config  # where everything but the cluster and the name comes from
    cluster: str  # the app's own name for the cluster

    @property
    def prefix(self) -> str:
        """What the name of every role of this cluster and environment starts with, such
        as slp_local_dev_."""
        platform = self.config.platform_short_name
        return f"{platform}_{self.cluster}_{self.config.environment_slug}"

    def human(self, name: str) -> RoleName:
        """The login role of a person, such as slp_local_dev_human_alice."""
        return self._checked(name=f"{self.prefix}{self.config.human_slug}{name}")

    def service_account(self, name: str) -> RoleName:
        """The login role of a program, such as slp_local_dev_serviceacc_pipeline."""
        return self._checked(
            name=f"{self.prefix}{self.config.service_account_slug}{name}"
        )

    def group(self, name: str) -> RoleName:
        """A role that cannot log in, such as the team slp_local_dev_analyst."""
        role_name = self._checked(name=f"{self.prefix}{name}")
        self.require(name=role_name, login=False)
        return role_name

    def schema(self, catalog: str, schema: str, role_type: RoleType) -> RoleName:
        """The role that holds a schema's privileges, such as
        slp_local_dev_warehouse_finance_read."""
        return self.group(name=f"{catalog}_{schema}_{role_type}")

    def catalog_create(self, catalog: str) -> RoleName:
        """The role that may create schemas in a catalog, such as
        slp_local_dev_warehouse_create."""
        return self.group(name=f"{catalog}_create")

    def _checked(self, name: str) -> RoleName:
        role_name = RoleName(name)
        require_role_name(name=role_name)
        return role_name

    def require(self, name: RoleName, login: bool) -> None:
        """Raises unless the name is one built here for a role of its kind."""
        problem = self.problem(name=name, login=login)
        if problem is not None:
            raise ValueError(problem)

    def problem(self, name: RoleName, login: bool) -> str | None:
        """Why the name cannot be one of a role of its kind here. None = it can."""
        not_a_name = role_name_problem(name=name)
        if not_a_name is not None:
            return not_a_name
        prefix = self.prefix
        if not name.startswith(prefix):
            return f"role {name!r} must start with {prefix!r}"
        slugs = (self.config.human_slug, self.config.service_account_slug)
        if login != name.removeprefix(prefix).startswith(slugs):
            expected = " or ".join(f"{prefix}{slug}" for slug in slugs)
            return (
                f"role {name!r}: a role that can log in must start with {expected}, "
                "and no other role may"
            )
        return None
