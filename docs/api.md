# API

The API is what a web app talks to. It reads the declaration from the
[store](store.md). Of the declaration it can edit the roles, one at a time.

```sh
uvicorn api.app:app
```

It needs [FastAPI](https://fastapi.tiangolo.com/) and
[uvicorn](https://www.uvicorn.org/). `/docs` on the running server lists every
route with what it returns.

The platform is the clusters that one running API manages. Its name is
`platform_name` of the [config](../README.md#configuration), which can come from a file
and is read again for each call and each check of the timers. Its
[short name](roles.md#names), `platform_short_name`, is part of the name of every role. Each cluster in the
store is part of one platform, and the API only sees and reconciles the clusters
of its own: every route below is about those.

| Route | What it returns |
| --- | --- |
| `GET /platform` | The platform's name and its clusters. |
| `GET /clusters` | The platform's clusters: name, host, port, whether their changes are applied, and their pulse timer. |
| `PUT /clusters/{cluster}/apply-changes?apply=true` | Turns applying on or off for the cluster. Returns the cluster. |
| `PUT /clusters/{cluster}/pulse-interval?minutes=15` | Sets the cluster's pulse timer, from 5 to 1440 minutes. Without `minutes` the timer is turned off. Returns the cluster. |
| `GET /clusters/{cluster}/roles` | The roles that are declared for the cluster. |
| `PUT /clusters/{cluster}/roles` | The same as below for a list of roles: all are saved, or none. Roles that are not in the list are left alone. Returns the roles. |
| `PUT /clusters/{cluster}/roles/{role}` | Declares the role, or replaces what is declared for it. Returns the role. |
| `DELETE /clusters/{cluster}/roles/{role}` | Takes the role out of the declaration, with its memberships and grants. Returns nothing, with status `204`. |
| `POST /clusters/{cluster}/pulses` | Runs one pulse of the cluster now, whatever its timer says, and returns its runs. |
| `GET /clusters/{cluster}/catalogs/{catalog}/plan` | What the next [reconcile](reconcile.md) of that catalog would do. The cluster is only read. |
| `POST /clusters/{cluster}/catalogs/{catalog}/dry-run` | Makes the plan, runs its changes and rolls them back. Returns the plan, and the error if PostgreSQL refused a change. |
| `GET /pulses?cluster=&limit=50` | The latest pulses, of one cluster when given, with when each started and finished. |
| `GET /runs?cluster=&pulse=&limit=50` | The latest runs, of one cluster or one pulse when given. |

A plan comes back like this:

```json
{
  "host": "db.example.com",
  "port": 5432,
  "catalog": "warehouse",
  "changes": [
    {"kind": "+", "description": "create role slp_local_dev_human_bob", "catalog": null},
    {"kind": "-", "description": "revoke CONNECT on catalog warehouse from slp_local_dev_leftover", "catalog": "warehouse"}
  ],
  "orphaned_roles": [
    {"name": "slp_local_dev_human_contractor", "owned_objects": ["table raw.imports"]}
  ],
  "warnings": [
    {"message": "schema finance does not exist yet, so its grants were not planned", "catalog": "warehouse"}
  ]
}
```

`kind` is `+`, `-` or `~`, as in the plan's text. A change with no catalog is to the
cluster's roles or memberships. The SQL statements are left out, because they can
hold a password hash.

| Status | When |
| --- | --- |
| `404` | The platform has no cluster of that name, or the role to delete is not declared. |
| `422` | Pulse minutes outside 5 to 1440, or a role with a field that is not valid, with `hashed_password`, or with another name than the one in the path. |
| `409` | What is stored breaks a rule, or the plan could not work, such as a catalog that is not declared. Also an edit that would break a rule, which is then not saved. The message says which. |

## Roles

A role comes back like this:

```json
{
  "name": "slp_local_dev_human_alice",
  "login": true,
  "member_of": ["slp_local_dev_senior_analyst", "slp_local_dev_warehouse_raw_read"],
  "member_until": {"slp_local_dev_warehouse_raw_read": "2027-12-16T23:00:00Z"},
  "superuser": false,
  "inherit": true,
  "create_role": false,
  "create_catalog": false,
  "replication": false,
  "bypass_rls": false,
  "unlimited_connections": true,
  "connection_limit": null,
  "valid_until": null,
  "config": {},
  "comment": null
}
```

These are the fields of `Role` in [postgres/role.py](../postgres/role.py), without
`hashed_password`, which is never returned. `PUT` takes the same fields, and `name`
must be the role in the path. The role is replaced as a whole: a field that is left
out gets its default, so send every field when editing. The password is the
exception. It cannot be set here, and an edit keeps the one the role has.

`member_until` says when each membership in `member_of` ends. Every one must be there, or the role
is refused with `409`. Only a schema's write role is in its read role without one. The date must have
a time zone. An ended membership stays in the
declaration, and [a plan leaves it out](reconcile.md#memberships-that-end).

An edit only changes the store. It reaches the cluster at its next reconcile, when
applying is on for the cluster. A deleted role is then dropped from the cluster. A
role that is the declared owner of a schema cannot be deleted: the store would delete
the schema's declaration with it.

## Dry run

A dry run goes one step further than the plan: it runs every change in a
transaction and rolls it back. That shows what a plan cannot, such as a change
PostgreSQL refuses because the app's own role lacks a permission. Nothing is
changed, and it is not recorded as a run. While it runs it holds the same locks as
a real apply.

```json
{
  "plan": {},
  "error": "permission denied to create role in change 1 of 3: create role slp_local_dev_human_bob"
}
```

`plan` is in the form shown above. `error` is `null` when every change ran.

## How an edit reaches a cluster

The web app and the reconcile never talk to each other. The store is between them:
the web app's edits are written to it, and each reconcile reads the declaration
back from it.

```mermaid
flowchart TD
    web["Web app"]
    api["API routes"]
    store[("Store: the declaration, the pulses and the runs")]
    subgraph loop["Reconcile, once a minute"]
        platform["reconcile_platform: every cluster of the platform that is due"]
        cluster["reconcile_cluster: one pulse, each declared catalog"]
        catalog["reconcile_catalog: one run"]
        platform --> cluster --> catalog
    end
    managed[("Managed cluster")]

    web -- "edits and reads" --> api
    api -- "writes the declaration" --> store
    store -- "clusters that are due" --> platform
    store -- "declared catalogs" --> cluster
    store -- "the declaration" --> catalog
    managed -- "current state" --> catalog
    catalog -- "applies the plan" --> managed
    catalog -- "records the run and its plan" --> store
    store -- "plans, pulses and runs" --> api
```

The plan is not passed in anywhere. `reconcile_catalog` makes it from the
declaration and the catalog's current state, each time.

Only roles can be edited through the API so far. The rest of the declaration is
written with `save_cluster`: see [store](store.md).

## Pulses and runs

A pulse is one time the API reconciles one cluster. Each cluster has its own timer,
`pulse_minutes`: how many minutes pass between two of its pulses, from 5 to 1440,
which is once a day. A cluster whose timer is off gets a pulse only when one is
asked for with `POST /clusters/{cluster}/pulses`.

A cluster that is new in the store gets the `pulse_minutes` of the
[config](../README.md#configuration), 10 unless set.

Once a minute the API looks at the timers. A cluster is due when its latest pulse
started at least its `pulse_minutes` ago, or when it never had one. That is read
from the stored pulses, so restarting the API does not start every cluster again.

In a pulse, each catalog that is declared for the cluster gets a run: the cluster
is read, the plan is made, and the run is stored with the plan. A cluster that
declares no catalog gets one run, connected to the catalog `postgres`, for its
roles and memberships.

| Outcome of a run | What happened |
| --- | --- |
| `previewed` | The plan was only recorded. This is what a cluster starts with. |
| `applied` | The plan's changes were committed, all of them or none. A plan with no changes is also `applied`. |
| `failed` | Nothing was changed. `error` says why, and `plan` is empty when it failed before there was one. |

A new cluster is only previewed, because its first plan removes every role of the
environment that is not declared. Look at the plan, then turn applying on with
`PUT /clusters/{cluster}/apply-changes?apply=true`.

A run comes back like this, with `plan` in the form shown above:

```json
{
  "id": 2,
  "pulse": 2,
  "cluster": "local",
  "catalog": "warehouse",
  "started_at": "2026-12-14T13:28:03.134498+01:00",
  "finished_at": "2026-12-14T13:28:03.149477+01:00",
  "outcome": "applied",
  "error": null,
  "plan": {}
}
```

## Connections

Both connections take what is not given from the libpq environment variables, such
as `PGUSER` and `PGPASSWORD`. The one to the store also takes its host, port and
catalog from them (`PGHOST`, `PGPORT`, `PGDATABASE`). The one to a managed cluster
goes to the host and port stored for it, or uses its DSN when there is a
[clusters file](store.md#the-clusters-file).
