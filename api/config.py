from __future__ import annotations
from dataclasses import dataclass, field
from functools import partial
from plenv import env_var, env_var_bool, env_var_int
from api.reconciling.reading.postgres_versions import QUERIES_BY_VERSION
from shared.environment import text_or_file
from shared.role_names import RoleNameConfig
from shared.validation import require_reconcile_minutes


@dataclass(frozen=True)
class Config(RoleNameConfig):
    """No PostgreSQL equivalent: the settings of the API, passed to whatever needs them.
    The ones that role names are made of come from RoleNameConfig.

    A value not given is read from its environment variable, and has a default if
    that is unset.
    """

    # The name of the platform: the clusters that one running app manages. A cluster
    # in the store belongs to one platform, and the app only sees its own.
    # RK_PLATFORM_NAME, or the text of the file that RK_PLATFORM_NAME_FILE names, or
    # "rolekeeper".
    platform_name: str = field(
        default_factory=partial(text_or_file, "RK_PLATFORM_NAME", "rolekeeper")
    )
    # The major version of the PostgreSQL cluster, which decides the queries that
    # read its state. RK_POSTGRES_VERSION, or 18.
    postgres_version: int = field(
        default_factory=partial(env_var_int, "RK_POSTGRES_VERSION", 18, required=True)
    )
    # Whether anything may be granted to PUBLIC, PostgreSQL's word for every role.
    # When False, a ClusterDeclaration refuses a grant with public=True.
    # RK_ALLOW_PUBLIC ("true" or "false"), or True.
    allow_public: bool = field(
        default_factory=partial(env_var_bool, "RK_ALLOW_PUBLIC", True, required=True)
    )
    # Whether a plan compares the comment of a role that already exists with the
    # declared one, and sets it when they differ. When False, a comment is only set
    # when the role is created. RK_COMPARE_ROLE_COMMENTS ("True" or "False"), or
    # False.
    compare_role_comments: bool = field(
        default_factory=partial(
            env_var_bool, "RK_COMPARE_ROLE_COMMENTS", False, required=True
        )
    )
    # The same as compare_role_comments, for a role's settings (ALTER ROLE ... SET).
    # RK_COMPARE_ROLE_SETTINGS, or False.
    compare_role_settings: bool = field(
        default_factory=partial(
            env_var_bool, "RK_COMPARE_ROLE_SETTINGS", False, required=True
        )
    )
    # The file that lists the clusters, each with its name and URI: see
    # api.storing.clusters. None = the clusters are only those saved in the store, and
    # are connected to with the libpq environment variables. RK_CLUSTERS_FILE, or None.
    clusters_file: str | None = field(
        default_factory=partial(env_var, "RK_CLUSTERS_FILE", should_print_unset=False)
    )
    # The schema that the store's tables are in: see api.storing.tables.
    # RK_STORE_SCHEMA, or "zzz_store".
    store_schema: str = field(
        default_factory=partial(env_var, "RK_STORE_SCHEMA", "zzz_store", required=True)
    )
    # How many minutes pass between two reconciles of a cluster, for a cluster that is
    # new in the store: see api.reconciling.reconcile. Each cluster then has its own. At
    # least 5, and at most 1440, which is once a day. 0 = a new cluster starts with
    # its timer off. RK_RECONCILE_MINUTES, or 10.
    reconcile_minutes: int = field(
        default_factory=partial(env_var_int, "RK_RECONCILE_MINUTES", 10, required=True)
    )
    # Whether setup_logging shows everything that happens, at the DEBUG level, and
    # not only INFO and above. RK_DEBUG ("True" or "False"), or False.
    debug: bool = field(
        default_factory=partial(env_var_bool, "RK_DEBUG", False, required=True)
    )
    # The same as debug, for the read step only. RK_DEBUG_READ, or False.
    debug_read: bool = field(
        default_factory=partial(env_var_bool, "RK_DEBUG_READ", False, required=True)
    )
    # The same as debug, for the plan step only. RK_DEBUG_PLAN, or False.
    debug_plan: bool = field(
        default_factory=partial(env_var_bool, "RK_DEBUG_PLAN", False, required=True)
    )
    # The same as debug, for the apply step only. RK_DEBUG_APPLY, or False.
    debug_apply: bool = field(
        default_factory=partial(env_var_bool, "RK_DEBUG_APPLY", False, required=True)
    )

    def __post_init__(self) -> None:
        super().__post_init__()
        if not self.platform_name:
            raise ValueError("platform_name cannot be empty")
        if self.clusters_file == "":
            raise ValueError("clusters_file cannot be empty")
        if self.reconcile_minutes != 0:
            require_reconcile_minutes(minutes=self.reconcile_minutes)
        if self.postgres_version not in QUERIES_BY_VERSION:
            supported = ", ".join(str(version) for version in QUERIES_BY_VERSION)
            raise ValueError(
                f"PostgreSQL {self.postgres_version} is not supported; "
                f"supported: {supported}"
            )
