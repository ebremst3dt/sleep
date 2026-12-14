from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum
from config import Config
from postgres.role import RoleName, require_role_name


class RoleType(StrEnum):
    """No PostgreSQL equivalent: the level a schema role stands for, used as the
    suffix of its name."""

    READ = "read"  # USAGE on the schema and SELECT on its tables
    WRITE = "write"  # read, plus INSERT, UPDATE, DELETE and sequence USAGE


@dataclass(frozen=True)
class RoleNames:
    """No PostgreSQL equivalent: builds every role name the way the config says, so
    the config is given once here and not with each name."""

    config: Config  # where the prefix, the environment and the two slugs come from

    @property
    def prefix(self) -> str:
        """What every role name of this environment starts with, such as zzz_dev_."""
        return f"{self.config.role_prefix}{self.config.environment_slug}"

    def human(self, name: str) -> RoleName:
        """The login role of a person, such as zzz_dev_human_alice."""
        return self._checked(f"{self.prefix}{self.config.human_slug}{name}")

    def service_account(self, name: str) -> RoleName:
        """The login role of a program, such as zzz_dev_serviceacc_pipeline."""
        return self._checked(f"{self.prefix}{self.config.service_account_slug}{name}")

    def group(self, name: str) -> RoleName:
        """A role that cannot log in, such as the team zzz_dev_analyst."""
        role_name = self._checked(f"{self.prefix}{name}")
        self.require(role_name, login=False)
        return role_name

    def schema(self, catalog: str, schema: str, role_type: RoleType) -> RoleName:
        """The role that holds a schema's privileges, such as
        zzz_dev_warehouse_finance_read."""
        return self.group(f"{catalog}_{schema}_{role_type}")

    def catalog_create(self, catalog: str) -> RoleName:
        """The role that may create schemas in a catalog, such as
        zzz_dev_warehouse_create."""
        return self.group(f"{catalog}_create")

    def _checked(self, name: str) -> RoleName:
        role_name = RoleName(name)
        require_role_name(role_name)
        return role_name

    def require(self, name: RoleName, login: bool) -> None:
        """Raises unless the name is one built here for a role of its kind."""
        prefix = self.prefix
        if not name.startswith(prefix):
            raise ValueError(f"role {name!r} must start with {prefix!r}")
        slugs = (self.config.human_slug, self.config.service_account_slug)
        if login != name.removeprefix(prefix).startswith(slugs):
            expected = " or ".join(f"{prefix}{slug}" for slug in slugs)
            raise ValueError(
                f"role {name!r}: a role that can log in must start with {expected}, "
                "and no other role may"
            )
