# rolekeeper

rolekeeper is a Python API that creates [resources](docs/resources.md) in PostgreSQL.

# Requirements

- [PostgreSQL 18](https://www.postgresql.org/docs/release/18.0/)
- [psycopg 3](https://www.psycopg.org/psycopg3/docs/)
- plenv 1.0.0, which reads the environment variables. It is not on PyPI, but in the Artifactory that
  [requirements.txt](gui/requirements.txt) names.

# Setup

[Setup](docs/setup.md) has every environment variable and secret file that is needed to run the app,
with their formats.

# Configuration

```python
config = Config(
    platform_name="rolekeeper",
    platform_short_name="slp",
    environment_slug="dev_",
    human_slug="human_",
    service_account_slug="serviceacc_",
    postgres_version=18,
    allow_public=True,
    compare_role_comments=False,
    compare_role_settings=False,
    create_schemas=False,
    clusters_file=None,
    store_schema="zzz_store",
    reconcile_minutes=10,
    debug=False,
    debug_read=False,
    debug_plan=False,
    debug_apply=False,
)
```

| Setting | Environment variable | Default | What it does |
| --- | --- | --- | --- |
| `platform_name` | `RK_PLATFORM_NAME`, or `RK_PLATFORM_NAME_FILE` for a file that holds it, such as a mounted secret | `rolekeeper` | The name of the platform: the clusters that one running [API](docs/api.md) manages. A cluster in the [store](docs/store.md) belongs to one platform, and the API only sees its own. Changing it needs [one more step](docs/store.md#renaming-a-platform). |
| `platform_short_name` | `RK_PLATFORM_SHORT_NAME`, or `RK_PLATFORM_SHORT_NAME_FILE` for a file that holds it | `slp` | The platform's name in short: at most 8 lowercase letters and digits, starting with a letter. Starts the [name of every role](docs/roles.md#names), such as `slp_local_dev_analyst`, where `local` is the cluster. Changing it [renames every role](docs/store.md#changing-the-short-name). |
| `environment_slug` | `RK_ENVIRONMENT_SLUG` | `dev_` | Follows the cluster in every role name, such as `slp_local_dev_analyst`. |
| `human_slug` | `RK_HUMAN_SLUG` | `human_` | Follows the environment in a person's login role, such as `slp_local_dev_human_alice`. |
| `service_account_slug` | `RK_SERVICE_ACCOUNT_SLUG` | `serviceacc_` | Follows the environment in a program's login role, such as `slp_local_dev_serviceacc_pipeline`. |
| `postgres_version` | `RK_POSTGRES_VERSION` | `18` | The major version of the PostgreSQL cluster. Only 18 is supported. |
| `allow_public` | `RK_ALLOW_PUBLIC` | `true` | Whether anything may be [granted to PUBLIC](docs/public-schemas.md). When `false`, a public grant is refused. |
| `compare_role_comments` | `RK_COMPARE_ROLE_COMMENTS` | `False` | Whether a [plan](docs/reconcile.md) compares the comment of a role that already exists, and sets it when it differs. When `False`, a comment is only set when the role is created. |
| `compare_role_settings` | `RK_COMPARE_ROLE_SETTINGS` | `False` | The same as `compare_role_comments`, for a role's settings. |
| `create_schemas` | `RK_CREATE_SCHEMAS` | `False` | Whether a [plan](docs/reconcile.md) creates a declared schema that is not in the catalog. When `False`, the schema is left for its pipeline to create, and its grants are not planned until it exists. |
| `clusters_file` | `RK_CLUSTERS_FILE` | none | A file, such as a mounted secret, that [lists the clusters](docs/store.md#the-clusters-file) with the name and URI of each. Without it the clusters are only those that were saved in the store. |
| `store_schema` | `RK_STORE_SCHEMA` | `zzz_store` | The schema that the tables of the [store](docs/store.md) are in. |
| `reconcile_minutes` | `RK_RECONCILE_MINUTES` | `10` | How many minutes pass between two [reconciles](docs/api.md#reconciles) of a cluster, for a cluster that is new in the store. Each cluster then has its own. At least `5`, and at most `1440`, which is once a day. With `0` a new cluster starts with its timer off. |
| `debug` | `RK_DEBUG` | `False` | Whether [logging](docs/logging.md) shows everything that happens, and not only the main events. |
| `debug_read` | `RK_DEBUG_READ` | `False` | The same as `debug`, for the read step only. |
| `debug_plan` | `RK_DEBUG_PLAN` | `False` | The same as `debug`, for the plan step only. |
| `debug_apply` | `RK_DEBUG_APPLY` | `False` | The same as `debug`, for the apply step only. |

# More

- [Architecture](docs/architecture.md): diagrams of the parts, from the page to the clusters.
- [How roles inherit from each other](docs/roles.md): the role diagram, how roles
  are named, and how to look up what one role has access to.
- [Granters](docs/granters.md): who may decide the members of a role, and the three
  kinds of account.
- [Schemas everyone may read](docs/public-schemas.md).
- [The order things have to happen in](docs/running-order.md).
- [Logging](docs/logging.md).
- [Reconcile](docs/reconcile.md): read the server, plan the changes, apply them.
- [Store](docs/store.md): the declaration in PostgreSQL tables, for an application
  to edit.
- [API](docs/api.md): what a web app talks to.
- [GUI](docs/gui.md): the web app, its login and how to run it.
- [Pome notation](docs/pome-notation.md): roles as text, for export, import and snapshots.
