# Store

The store keeps what is declared for each managed cluster in PostgreSQL tables, so
that an application can edit it. It is the app's own state. The tables are in the
schema that the [config](../README.md#configuration) names as `store_schema`,
`zzz_store` unless set, and are defined in [store/tables.py](../store/tables.py).

Keep the store in a catalog that the app does not manage, so that a mistake in a
declaration can never reach it.

```python
from store.declaration import create_tables, load_existing_cluster, save_cluster

create_tables(store_connection, config)  # once
save_cluster(store_connection, "local", cluster)  # replace what is declared
store_connection.commit()
cluster = load_existing_cluster(
    store_connection, "local", config, cluster_connection
)
```

`store_connection` is a connection to the catalog with the tables.
`cluster_connection` is the one to the managed cluster. `load_existing_cluster` returns a `Cluster`, which a
[plan](reconcile.md) is made from like any other.

| Table | What a row is |
| --- | --- |
| `cluster` | One managed cluster, with the platform it is part of, the host and port it is reached at, whether a pulse applies its changes, and its pulse timer. |
| `role` | A declared role with its attributes. The password is stored only as a SCRAM-SHA-256 hash. |
| `membership` | A role that is a member of another. |
| `membership_admin` | A role that may decide the members of another: see [granters](granters.md). |
| `catalog` | A catalog of the managed cluster that has declared grants or schemas. |
| `schema` | A declared schema, with its owner. |
| `table_creator` | A role besides the owner that creates tables in a schema. |
| `privilege_grant` | Privileges for one role, or for PUBLIC, on a catalog, a schema, or all tables or all sequences of a schema. |
| `pulse` | One time the [API](api.md) reconciled a cluster. |
| `run` | One reconcile of one catalog within a pulse: its outcome, its error if it failed, and its plan. |

A cluster that is saved for the first time becomes part of the platform that the
[config](../README.md#configuration) names as `platform_name`. Every function only
sees the clusters of that platform, so several platforms can share one store. A
cluster name is still unique in the whole store.

Deleting a row deletes what depends on it: a role takes its memberships and grants
with it, and a cluster everything.

What the tables do not check, `load_existing_cluster` does: it builds the `Cluster`, which
raises for a declaration that breaks a rule, such as a role name that does not
follow the naming rule.

Not stored:

- The settings of the [config](../README.md#configuration): `load_existing_cluster` takes
  them from its caller.
- Of a catalog, anything but its name, grants and schemas.
- The order of roles, memberships and table creators: they come back by name.
