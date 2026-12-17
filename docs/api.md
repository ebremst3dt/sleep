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
| `GET /clusters` | The platform's clusters: name, host, port and their timer. |
| `PUT /clusters/{cluster}/reconcile-interval?minutes=15` | Sets the cluster's timer, from 5 to 1440 minutes. Without `minutes` the timer is turned off. Returns the cluster. |
| `GET /clusters/{cluster}/roles` | The roles that are declared for the cluster. |
| `PUT /clusters/{cluster}/roles` | The same as below for a list of roles: all are saved, or none. Roles that are not in the list are left alone. Returns the roles. |
| `PUT /clusters/{cluster}/roles/{role}` | Declares the role, or replaces what is declared for it. Returns the role. |
| `DELETE /clusters/{cluster}/roles/{role}` | Takes the role out of the declaration, with its memberships and grants. Returns nothing, with status `204`. |
| `POST /clusters/{cluster}/reconcile` | Reconciles the cluster now, whatever its timer says, and returns how each [step](#reconciles) went. |
| `GET /clusters/{cluster}/plan` | What the next reconcile of the cluster would do: a [plan](reconcile.md) for each step. The cluster is only read. |
| `GET /reconcile-results?cluster=&limit=50` | How the latest [reconciles](#reconciles) went, of one cluster when given. |

The plan of a step comes back like this:

```json
{
  "host": "db.example.com",
  "port": 5432,
  "catalog": "warehouse",
  "changes": [
    {"kind": "+", "description": "grant USAGE on schema raw to slp_local_dev_warehouse_raw_read", "catalog": "warehouse"},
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

`kind` is `+`, `-` or `~`, as in the plan's text. A plan's `catalog` is `null` in the steps
`roles` and `cleanup`. A change to the cluster's roles or memberships has `null` too, and what the
`cleanup` takes back in a catalog has that catalog. The SQL statements are left out, because they can
hold a password hash.

| Status | When |
| --- | --- |
| `404` | The platform has no cluster of that name, or the role to delete is not declared. |
| `422` | Reconcile minutes outside 5 to 1440, or a role with a field that is not valid, with `hashed_password`, or with another name than the one in the path. |
| `409` | The edit would break a rule, so it is not saved. Also the plan of a cluster that there is no way to connect to, such as one that is not in the [clusters file](store.md#the-clusters-file). The message says which. |

A plan that fails is not an error status: the [step](#reconciles) that failed says
why, such as a cluster that does not answer.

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

An edit only changes the store. It reaches the cluster at its next reconcile. A deleted role is then dropped from the cluster. A
role that is the declared owner of a schema cannot be deleted: the store would delete
the schema's declaration with it. Nor can the only table creator of a schema that has no owner.

## Plan

`GET /clusters/{cluster}/plan` returns what the next reconcile would do, as `roles`, `catalogs` and
`cleanup` in the form of a [reconcile's result](#reconciles). Nothing is changed or recorded, so there is no
`id`.

A plan is made before anything is changed, so its `cleanup` can take back privileges that the
reconcile's `catalogs` will already have revoked.

A plan cannot tell whether PostgreSQL will accept the changes, such as when the app's own role lacks
a permission. That is found out in the reconcile: the step then has `success` as `false`, none of its changes are
made, and it has both the plan and the error:

```text
permission denied to create role in change 1 of 3: create role slp_local_dev_human_bob
```

## How an edit reaches a cluster

The web app and the reconcile never talk to each other. The store is between them:
the web app's edits are written to it, and each reconcile reads the declaration
back from it.

```mermaid
flowchart TD
    web["Web app"]
    api["API routes"]
    store[("Store: the declaration and the results")]
    subgraph loop["Reconcile, once a minute"]
        platform["reconcile_platform: every cluster that is due"]
        cluster["reconcile_cluster: one cluster"]
        roles["1. reconcile_cluster_roles"]
        catalogs["2. reconcile_catalog, for each declared catalog"]
        cleanup["3. drop_undeclared_roles"]
        platform --> cluster --> roles --> catalogs --> cleanup
    end
    managed[("Managed cluster")]

    web -- "edits and reads" --> api
    api -- "writes the declaration" --> store
    store -- "clusters that are due" --> platform
    store -- "the declaration" --> cluster
    cluster -- "saves the result, with the plan of each step" --> store
    managed -- "current state, to each step" --> loop
    loop -- "applies the plan of each step" --> managed
    store -- "results" --> api
```

The plan is not passed in anywhere. Each step makes its own from the declaration and the
cluster's current state. The declaration is loaded once, when the reconcile starts, so an edit
during a reconcile waits for the next one.

Only roles can be edited through the API so far. The rest of the declaration is
written with `save_cluster_declaration`: see [store](store.md).

## Reconciles

A reconcile is one time the API reconciles one cluster. Each cluster has its own timer,
`reconcile_minutes`: how many minutes pass between two of its reconciles, from 5 to 1440,
which is once a day. A cluster whose timer is off is only reconciled when that is
asked for with `POST /clusters/{cluster}/reconcile`.

A cluster that is new in the store gets the `reconcile_minutes` of the
[config](../README.md#configuration), 10 unless set.

Once a minute the API looks at the timers. A cluster is due when its latest reconcile
started at least its `reconcile_minutes` ago, or when it never had one. That is read
from the stored results, so restarting the API does not start every cluster again.

A reconcile has three parts, in this order. Each step reads the cluster, makes its plan and
applies it. The changes of a step are one transaction, except in the `cleanup`, which has one for
each catalog and one for the drops.

| Part | What it does | Connected to |
| --- | --- | --- |
| `roles` | Creates and alters roles, adds and removes memberships, and locks the roles that are not declared. | `postgres` |
| `catalogs` | One step for each declared catalog: grants and revokes, on the catalog and on its schemas. | That catalog |
| `cleanup` | Takes back every privilege of the roles that are not declared, and drops them. | Each declared catalog where such a role has something, then `postgres` |

When `roles` fails, the rest is skipped, because it needs the roles: `catalogs` is then empty and
`cleanup` is `null`. When one catalog fails, the other catalogs and the cleanup still go on. New
roles then lack their grants in that catalog until a later reconcile succeeds.

Each step has `success`. When it is `true`, the plan's changes were committed, all of them or none. A
plan with no changes is also a success. When it is `false`, nothing was changed: `error` says why, and
`plan` is `null` when it failed before there was one. Only the `cleanup` can have changed something
then: when one catalog fails it goes on with the others, and drops the roles that no catalog needs. In a [plan](#plan), `true` only means that the
plan could be made.

The first reconcile of a new cluster already applies its plans: it removes every role of the
environment that is not declared. See [setup](setup.md#4-look-at-the-plan-of-a-new-cluster) for how
to look at the plan first.

The result of a reconcile comes back like this, with each `plan` in the form shown above:

```json
{
  "id": 2,
  "cluster": "main",
  "started_at": "2026-12-14T13:28:03.134498+01:00",
  "finished_at": "2026-12-14T13:28:03.249477+01:00",
  "roles": {
    "started_at": "2026-12-14T13:28:03.136120+01:00",
    "finished_at": "2026-12-14T13:28:03.171208+01:00",
    "success": true,
    "error": null,
    "plan": {}
  },
  "catalogs": [
    {
      "started_at": "2026-12-14T13:28:03.173004+01:00",
      "finished_at": "2026-12-14T13:28:03.210931+01:00",
      "success": true,
      "error": null,
      "plan": {},
      "catalog": "warehouse"
    }
  ],
  "cleanup": {
    "started_at": "2026-12-14T13:28:03.212377+01:00",
    "finished_at": "2026-12-14T13:28:03.247102+01:00",
    "success": true,
    "error": null,
    "plan": {}
  }
}
```

A reconcile is stored when it has finished, so one that is going on is not returned. If the API or
the store stops in the middle of one, what it changed in the cluster stays, but it is only in the
log, and the cluster is reconciled again at the next check.

## Connections

Both connections take what is not given from the libpq environment variables, such
as `PGUSER` and `PGPASSWORD`. The one to the store also takes its host, port and
catalog from them (`PGHOST`, `PGPORT`, `PGDATABASE`). The one to a managed cluster
goes to the host and port stored for it, or uses its URI when there is a
[clusters file](store.md#the-clusters-file).
