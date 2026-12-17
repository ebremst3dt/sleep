# Store

The store keeps what is declared for each managed cluster in PostgreSQL tables, so
that an application can edit it. It is the app's own state. The tables are in the
schema that the [config](../README.md#configuration) names as `store_schema`,
`zzz_store` unless set, and are defined in [storing/tables.py](../api/storing/tables.py).

Keep the store in a catalog that the app does not manage, so that a mistake in a
declaration can never reach it.

```python
from api.cluster import Cluster
from api.storing.store import Store

cluster = Cluster(name="local", uri="postgresql://rolekeeper:secret@localhost:5432")
with Store.connect(config=config) as store:
    store.create_tables()  # once
    store.track_clusters(clusters=[cluster])
    store.save_cluster_declaration(cluster_declaration=declaration)  # replace what is declared
    store.commit()
    store.settings(cluster=cluster)  # a ClusterSettings
    store.get_cluster_declaration(cluster=cluster)  # a ClusterDeclaration
```

`create_tables` can be run again. It adds what an older store is missing, such as the
end date of a membership. Run it after every upgrade of the app.

`Store.connect` connects to the catalog that the libpq environment variables name. It commits
when the block ends and rolls back when the block raises. `store.commit()` commits earlier. For
a connection that is open already, use `Store(connection=connection, config=config)`.

| Class | What it is |
| --- | --- |
| `Cluster` | The name and URI of a cluster. It can connect. |
| `ClusterSettings` | Where it is reached, and its timer. |
| `ClusterDeclaration` | What should be in it: roles, catalogs and grants. A [plan](reconcile.md) is made from it. |

A cluster must be tracked before its declaration can be saved. `save_cluster_declaration` refuses a
declaration that was made with another config than the store's.

| Table | What a row is |
| --- | --- |
| `cluster` | One managed cluster, with the platform it is part of, the host and port it is reached at, and its timer. |
| `role` | A declared role with its attributes. The password is stored only as a SCRAM-SHA-256 hash. |
| `membership` | A role that is a member of another, and when that ends if it does. |
| `membership_admin` | A role that may decide the members of another: see [granters](granters.md). |
| `catalog` | A catalog of the managed cluster that has declared grants or schemas. |
| `schema` | A declared schema, with its owner. |
| `table_creator` | A role besides the owner that creates tables in a schema. |
| `privilege_grant` | Privileges for one role, or for PUBLIC, on a catalog, a schema, or all tables or all sequences of a schema. |
| `reconcile_cluster_result` | One time the [API](api.md) reconciled a cluster. How it went for the roles, the catalogs and the cleanup is JSON, in the form that the API [returns](api.md#reconciles). |

An older store can also have the tables `pulse`, `run`, `reconcile_step` and `reconcile_result`,
with how earlier reconciles went. Nothing reads them any more, so they can be dropped.

A cluster that is tracked for the first time becomes part of the platform that the
[config](../README.md#configuration) names as `platform_name`. A `Store` only
sees the clusters of that platform, so several platforms can share one store. A
cluster name is still unique in the whole store.

### The clusters file

`clusters_file` in the [config](../README.md#configuration) names a file that lists the
clusters, one per line, as its name and its URI:

```text
# name = URI
main = postgresql://rolekeeper:secret@db.example.com:5432
reports = host=reports.example.com user=rolekeeper password=secret
```

The name can only have lowercase letters and digits, at most 16, because it is part of the
[name of every role](roles.md#names) in the cluster. The URI must say the host. A catalog in
it is not used: each declared catalog is connected to in turn.

`get_clusters` in [storing/clusters.py](../api/storing/clusters.py) reads the file. The
[API](api.md) calls it once a minute. A cluster that is new in the file is added to the store with
nothing declared, so roles can be added to it. A cluster that is taken out
of the file is no longer connected to, but it stays in the store with what is declared for it, and
in the GUI.

Only the name, host and port are stored, never the URI.

### Renaming a platform

The clusters carry the platform's name, so a new name in the config alone leaves the app
without clusters: it shows and reconciles none, and removes nothing. Give the rows the
new name too, and do the same for the requests and the audit of the [GUI](gui.md):

```sql
UPDATE zzz_store.cluster SET platform = 'new' WHERE platform = 'old';
UPDATE zzz_gui.request SET platform = 'new' WHERE platform = 'old';
UPDATE zzz_gui.audit_entry SET platform = 'new' WHERE platform = 'old';
```

If the name comes from a file, neither app needs a restart.

### Changing the short name

The `platform_short_name` and the cluster's name are part of the
[name of every role](roles.md#names), so changing either means new names for all of them.
With a new short name in the config alone, the stored roles no longer follow the naming rule:
no cluster is reconciled, the log says why, and nothing in the clusters changes.

Saving the cluster again with the new names makes the next reconcile create new roles. The
old ones stay in the cluster, with their access and what they own, because a plan leaves
roles with another prefix alone. Removing them is up to you.

### What is checked

Deleting a row deletes what depends on it: a role takes its memberships and grants
with it, and a cluster everything.

What the tables do not check, `Store.get_cluster_declaration` does: it builds the `ClusterDeclaration`, which
raises for a declaration that breaks a rule, such as a role name that does not
follow the naming rule.

Not stored:

- The settings of the [config](../README.md#configuration): a loaded
  declaration gets the config of the `Store`.
- Of a catalog, anything but its name, grants and schemas.
- The order of roles, memberships and table creators: they come back by name.
