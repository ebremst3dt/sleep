# sleep

sleep is a Python API that creates [resources](docs/resources.md) in PostgreSQL.

# Requirements

- [PostgreSQL 18](https://www.postgresql.org/docs/release/18.0/)
- [psycopg 3](https://www.psycopg.org/psycopg3/docs/)

# Configuration

```python
config = Config(
    role_prefix="zzz_",
    environment_slug="dev_",
    human_slug="human_",
    service_account_slug="serviceacc_",
    postgres_version=18,
    allow_public=True,
    compare_role_comments=False,
    compare_role_settings=False,
    create_schemas=False,
    platform_name="sleep",
    store_schema="zzz_store",
    pulse_minutes=10,
    debug=False,
    debug_read=False,
    debug_plan=False,
    debug_apply=False,
)
```

| Setting | Environment variable | Default | What it does |
| --- | --- | --- | --- |
| `role_prefix` | `ZZZ_ROLE_PREFIX` | `zzz_` | Starts the name of every role, such as `zzz_dev_analyst`. |
| `environment_slug` | `ZZZ_ENVIRONMENT_SLUG` | `dev_` | Follows the prefix in every role name, such as `zzz_dev_analyst`. |
| `human_slug` | `ZZZ_HUMAN_SLUG` | `human_` | Follows the environment in a person's login role, such as `zzz_dev_human_alice`. |
| `service_account_slug` | `ZZZ_SERVICE_ACCOUNT_SLUG` | `serviceacc_` | Follows the environment in a program's login role, such as `zzz_dev_serviceacc_pipeline`. |
| `postgres_version` | `ZZZ_POSTGRES_VERSION` | `18` | The major version of the PostgreSQL cluster. Only 18 is supported. |
| `allow_public` | `ZZZ_ALLOW_PUBLIC` | `true` | Whether anything may be [granted to PUBLIC](docs/public-schemas.md). When `false`, a public grant is refused. |
| `compare_role_comments` | `ZZZ_COMPARE_ROLE_COMMENTS` | `False` | Whether a [plan](docs/reconcile.md) compares the comment of a role that already exists, and sets it when it differs. When `False`, a comment is only set when the role is created. |
| `compare_role_settings` | `ZZZ_COMPARE_ROLE_SETTINGS` | `False` | The same as `compare_role_comments`, for a role's settings. |
| `create_schemas` | `ZZZ_CREATE_SCHEMAS` | `False` | Whether a [plan](docs/reconcile.md) creates a declared schema that is not in the catalog. When `False`, the schema is left for its pipeline to create, and its grants are not planned until it exists. |
| `platform_name` | `ZZZ_PLATFORM_NAME` | `sleep` | The name of the platform: the clusters that one running [API](docs/api.md) manages. A cluster in the [store](docs/store.md) belongs to one platform, and the API only sees its own. |
| `store_schema` | `ZZZ_STORE_SCHEMA` | `zzz_store` | The schema that the tables of the [store](docs/store.md) are in. |
| `pulse_minutes` | `ZZZ_PULSE_MINUTES` | `10` | How many minutes pass between two [pulses](docs/api.md#pulses-and-runs) of a cluster, for a cluster that is new in the store. Each cluster then has its own. At least `5`, and at most `1440`, which is once a day. With `0` a new cluster starts with its timer off. |
| `debug` | `ZZZ_DEBUG` | `False` | Whether [logging](docs/logging.md) shows everything that happens, and not only the main events. |
| `debug_read` | `ZZZ_DEBUG_READ` | `False` | The same as `debug`, for the read step only. |
| `debug_plan` | `ZZZ_DEBUG_PLAN` | `False` | The same as `debug`, for the plan step only. |
| `debug_apply` | `ZZZ_DEBUG_APPLY` | `False` | The same as `debug`, for the apply step only. |

# More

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
