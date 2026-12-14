from __future__ import annotations
from dataclasses import dataclass, field
from functools import partial
import os
from postgres.role import RoleName
from reconcile.reading.versions import QUERIES_BY_VERSION
from validation import require_pulse_minutes


def _environment_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _environment_bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).lower() == "true"


@dataclass(frozen=True)
class Config:
    """No PostgreSQL equivalent: the settings of this application, passed to whatever
    needs them.

    A value not given is read from its environment variable, and has a default if
    that is unset.
    """

    # Starts every role name, such as zzz_dev_analyst. PostgreSQL does not tell kinds of
    # role apart, so the name carries it. ZZZ_ROLE_PREFIX, or "zzz_".
    role_prefix: str = field(
        default_factory=partial(os.environ.get, "ZZZ_ROLE_PREFIX", "zzz_")
    )
    # Follows the prefix in every role name, such as zzz_dev_analyst, so that several
    # environments can share one cluster. ZZZ_ENVIRONMENT_SLUG, or "dev_".
    environment_slug: str = field(
        default_factory=partial(os.environ.get, "ZZZ_ENVIRONMENT_SLUG", "dev_")
    )
    # Follows the environment in a person's login role, such as zzz_dev_human_alice.
    # ZZZ_HUMAN_SLUG, or "human_".
    human_slug: str = field(
        default_factory=partial(os.environ.get, "ZZZ_HUMAN_SLUG", "human_")
    )
    # Follows the environment in a program's login role, such as zzz_dev_serviceacc_pipeline.
    # ZZZ_SERVICE_ACCOUNT_SLUG, or "serviceacc_".
    service_account_slug: str = field(
        default_factory=partial(
            os.environ.get, "ZZZ_SERVICE_ACCOUNT_SLUG", "serviceacc_"
        )
    )
    # The major version of the PostgreSQL cluster, which decides the queries that
    # read its state. ZZZ_POSTGRES_VERSION, or 18.
    postgres_version: int = field(
        default_factory=partial(_environment_int, "ZZZ_POSTGRES_VERSION", 18)
    )
    # Whether anything may be granted to PUBLIC, PostgreSQL's word for every role.
    # When False, a Cluster refuses a grant with public=True.
    # ZZZ_ALLOW_PUBLIC ("true" or "false"), or True.
    allow_public: bool = field(
        default_factory=partial(_environment_bool, "ZZZ_ALLOW_PUBLIC", True)
    )
    # Whether a plan compares the comment of a role that already exists with the
    # declared one, and sets it when they differ. When False, a comment is only set
    # when the role is created. ZZZ_COMPARE_ROLE_COMMENTS ("True" or "False"), or
    # False.
    compare_role_comments: bool = field(
        default_factory=partial(_environment_bool, "ZZZ_COMPARE_ROLE_COMMENTS", False)
    )
    # The same as compare_role_comments, for a role's settings (ALTER ROLE ... SET).
    # ZZZ_COMPARE_ROLE_SETTINGS, or False.
    compare_role_settings: bool = field(
        default_factory=partial(_environment_bool, "ZZZ_COMPARE_ROLE_SETTINGS", False)
    )
    # Whether a plan creates a declared schema that is not in the catalog. When
    # False, the schema is left for its pipeline to create, and its grants are not
    # planned until it exists. ZZZ_CREATE_SCHEMAS ("True" or "False"), or False.
    create_schemas: bool = field(
        default_factory=partial(_environment_bool, "ZZZ_CREATE_SCHEMAS", False)
    )
    # The name of the platform: the clusters that one running app manages. A cluster
    # in the store belongs to one platform, and the app only sees its own.
    # ZZZ_PLATFORM_NAME, or "sleep".
    platform_name: str = field(
        default_factory=partial(os.environ.get, "ZZZ_PLATFORM_NAME", "sleep")
    )
    # The schema that the store's tables are in: see store.tables. ZZZ_STORE_SCHEMA, or
    # "zzz_store".
    store_schema: str = field(
        default_factory=partial(os.environ.get, "ZZZ_STORE_SCHEMA", "zzz_store")
    )
    # How many minutes pass between two pulses of a cluster, for a cluster that is
    # new in the store: see api.loop. Each cluster then has its own. At least 5, and
    # at most 1440, which is once a day. 0 = a new cluster starts with its timer
    # off. ZZZ_PULSE_MINUTES, or 10.
    pulse_minutes: int = field(
        default_factory=partial(_environment_int, "ZZZ_PULSE_MINUTES", 10)
    )
    # Whether setup_logging shows everything that happens, at the DEBUG level, and
    # not only INFO and above. ZZZ_DEBUG ("True" or "False"), or False.
    debug: bool = field(default_factory=partial(_environment_bool, "ZZZ_DEBUG", False))
    # The same as debug, for the read step only. ZZZ_DEBUG_READ, or False.
    debug_read: bool = field(
        default_factory=partial(_environment_bool, "ZZZ_DEBUG_READ", False)
    )
    # The same as debug, for the plan step only. ZZZ_DEBUG_PLAN, or False.
    debug_plan: bool = field(
        default_factory=partial(_environment_bool, "ZZZ_DEBUG_PLAN", False)
    )
    # The same as debug, for the apply step only. ZZZ_DEBUG_APPLY, or False.
    debug_apply: bool = field(
        default_factory=partial(_environment_bool, "ZZZ_DEBUG_APPLY", False)
    )

    def __post_init__(self) -> None:
        if not self.platform_name:
            raise ValueError("platform_name cannot be empty")
        if self.pulse_minutes != 0:
            require_pulse_minutes(self.pulse_minutes)
        if self.postgres_version not in QUERIES_BY_VERSION:
            supported = ", ".join(str(version) for version in QUERIES_BY_VERSION)
            raise ValueError(
                f"PostgreSQL {self.postgres_version} is not supported; "
                f"supported: {supported}"
            )
        for part in (
            self.role_prefix,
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
