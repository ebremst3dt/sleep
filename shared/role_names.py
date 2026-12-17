from __future__ import annotations
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from plenv import env_var
from shared.environment import text_or_file
from shared.postgres.role import RoleName, require_role_name, role_name_problem
from shared.validation import LONGEST_PLATFORM, require_name_part


class RoleType(StrEnum):
    """No PostgreSQL equivalent: the level a schema role stands for, used as the
    suffix of its name."""

    READ = "read"  # USAGE on the schema and SELECT on its tables
    WRITE = "write"  # read, plus INSERT, UPDATE, DELETE and sequence USAGE


@dataclass(frozen=True)
class RoleNameConfig:
    """No PostgreSQL equivalent: the settings that every role name is made of. The API
    and the web app each read them, and need the same values.

    A value not given is read from its environment variable, and has a default if
    that is unset.
    """

    # The platform's name in short. Starts every role name, such as
    # slp_local_dev_analyst, and the name of the cluster follows it: see
    # RoleNames. RK_PLATFORM_SHORT_NAME, or the text of the file that
    # RK_PLATFORM_SHORT_NAME_FILE names, or "slp".
    platform_short_name: str = field(
        default_factory=partial(text_or_file, "RK_PLATFORM_SHORT_NAME", "slp")
    )
    # Follows the cluster in every role name, such as slp_local_dev_analyst, so that
    # several environments can share one cluster. RK_ENVIRONMENT_SLUG, or "dev_".
    environment_slug: str = field(
        default_factory=partial(env_var, "RK_ENVIRONMENT_SLUG", "dev_", required=True)
    )
    # Follows the environment in a person's login role, such as
    # slp_local_dev_human_alice. RK_HUMAN_SLUG, or "human_".
    human_slug: str = field(
        default_factory=partial(env_var, "RK_HUMAN_SLUG", "human_", required=True)
    )
    # Follows the environment in a program's login role, such as
    # slp_local_dev_serviceacc_pipeline.
    # RK_SERVICE_ACCOUNT_SLUG, or "serviceacc_".
    service_account_slug: str = field(
        default_factory=partial(
            env_var, "RK_SERVICE_ACCOUNT_SLUG", "serviceacc_", required=True
        )
    )

    def __post_init__(self) -> None:
        require_name_part(
            kind="platform_short_name",
            part=self.platform_short_name,
            longest=LONGEST_PLATFORM,
        )
        for part in (
            self.environment_slug,
            self.human_slug,
            self.service_account_slug,
        ):
            RoleName(part)  # the same syntax rule as a whole name
        if self.human_slug.startswith(
            self.service_account_slug
        ) or self.service_account_slug.startswith(self.human_slug):
            raise ValueError(
                f"slugs {self.human_slug!r} and {self.service_account_slug!r} "
                "cannot be told apart"
            )


@dataclass(frozen=True)
class RoleNames:
    """No PostgreSQL equivalent: builds the name of every role of one cluster:

    <platform_short_name>_<cluster>_<environment_slug><human_slug><name>

    with the service_account_slug for a program, and neither for a role that cannot log
    in."""

    config: RoleNameConfig  # where everything but the cluster and the name comes from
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
