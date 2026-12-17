from __future__ import annotations
from dataclasses import dataclass, field
from functools import partial
from plenv import env_var, env_var_bool, env_var_int, env_var_path
from postgres.role import RoleName
from reconciling.reading.postgres_versions import QUERIES_BY_VERSION
from validation import LONGEST_PLATFORM, require_name_part, require_reconcile_minutes


def _text_or_file(name: str, default: str) -> str:
    """The variable, or the text of the file that the variable ending in _FILE names,
    which is how a secret is usually mounted. A file that cannot be read is an error,
    and never the default."""
    text = env_var(name, should_print_unset=False)
    file = env_var_path(f"{name}_FILE", should_print_unset=False)
    if file is None:
        return text or default
    if text is not None:
        raise ValueError(f"set {name} or {name}_FILE, not both")
    return file.read_text().strip()


@dataclass(frozen=True)
class Config:
    """No PostgreSQL equivalent: the settings of this application, passed to whatever
    needs them.

    A value not given is read from its environment variable, and has a default if
    that is unset.
    """

    # The name of the platform: the clusters that one running app manages. A cluster
    # in the store belongs to one platform, and the app only sees its own.
    # RK_PLATFORM_NAME, or the text of the file that RK_PLATFORM_NAME_FILE names, or
    # "rolekeeper".
    platform_name: str = field(
        default_factory=partial(_text_or_file, "RK_PLATFORM_NAME", "rolekeeper")
    )
    # The platform's name in short. Starts every role name, such as
    # slp_local_dev_analyst, and the name of the cluster follows it: see
    # role_names.RoleNames. RK_PLATFORM_SHORT_NAME, or the text of the file that
    # RK_PLATFORM_SHORT_NAME_FILE names, or "slp".
    platform_short_name: str = field(
        default_factory=partial(_text_or_file, "RK_PLATFORM_SHORT_NAME", "slp")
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
    # Whether a plan creates a declared schema that is not in the catalog. When
    # False, the schema is left for its pipeline to create, and its grants are not
    # planned until it exists. RK_CREATE_SCHEMAS ("True" or "False"), or False.
    create_schemas: bool = field(
        default_factory=partial(env_var_bool, "RK_CREATE_SCHEMAS", False, required=True)
    )
    # The file that lists the clusters, each with its name and URI: see
    # store.clusters_file. None = the clusters are only those saved in the store, and are
    # connected to with the libpq environment variables. RK_CLUSTERS_FILE, or None.
    clusters_file: str | None = field(
        default_factory=partial(env_var, "RK_CLUSTERS_FILE", should_print_unset=False)
    )
    # The schema that the store's tables are in: see store.tables. RK_STORE_SCHEMA, or
    # "zzz_store".
    store_schema: str = field(
        default_factory=partial(env_var, "RK_STORE_SCHEMA", "zzz_store", required=True)
    )
    # How many minutes pass between two reconciles of a cluster, for a cluster that is
    # new in the store: see reconciling.reconcile. Each cluster then has its own. At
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
        if not self.platform_name:
            raise ValueError("platform_name cannot be empty")
        require_name_part(
            kind="platform_short_name",
            part=self.platform_short_name,
            longest=LONGEST_PLATFORM,
        )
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
