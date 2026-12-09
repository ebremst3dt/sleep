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
    debug=False,
    debug_read=False,
    debug_plan=False,
    debug_apply=False,
)
```

| Setting | Environment variable | Default | What it does |
| --- | --- | --- | --- |
| `role_prefix` | `SLEEP_ROLE_PREFIX` | `zzz_` | Starts the name of every role, such as `zzz_dev_analyst`. |
| `environment_slug` | `SLEEP_ENVIRONMENT_SLUG` | `dev_` | Follows the prefix in every role name, such as `zzz_dev_analyst`. |
| `human_slug` | `SLEEP_HUMAN_SLUG` | `human_` | Follows the environment in a person's login role, such as `zzz_dev_human_alice`. |
| `service_account_slug` | `SLEEP_SERVICE_ACCOUNT_SLUG` | `serviceacc_` | Follows the environment in a program's login role, such as `zzz_dev_serviceacc_pipeline`. |
| `postgres_version` | `SLEEP_POSTGRES_VERSION` | `18` | The major version of the PostgreSQL cluster. Only 18 is supported. |
| `allow_public` | `SLEEP_ALLOW_PUBLIC` | `true` | Whether anything may be [granted to PUBLIC](docs/public-schemas.md). When `false`, a public grant is refused. |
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
