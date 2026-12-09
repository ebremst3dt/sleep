# Reconcile

Reconciling makes the cluster match what is declared. The code is in
[reconcile/](../reconcile/).

```python
state = read_cluster_state(config, connection)
plan = make_plan(cluster, state)
print(plan)
apply_plan(plan, connection)
```

| Step | Needs a Postgres connection | What happens | Where |
| --- | --- | --- | --- |
| 1. Validate | No | The declaration is checked against itself as it is built. | `Role`, `Cluster`, `RoleName` |
| 2. Read | Yes, read-only | Fetch the environment's roles, and the memberships and privileges they hold now. | `read_cluster_state` |
| 3. Plan | No | Compare and list the steps needed. | `make_plan` |
| 4. Check | No | Refuse the plan if it cannot work. | `make_plan` |
| 5. Apply | Yes, writes | Run the steps in one transaction. | `apply_plan` |

## PostgreSQL versions

`postgres_version` in the [config](../README.md#configuration) picks the set of read
queries. `read_cluster_state` refuses a cluster of any other version. Each supported
version has a file in [reconcile/read/](../reconcile/read/), listed in
[versions.py](../reconcile/read/versions.py). Only 18 is supported.

## What a plan contains

```text
1. create role zzz_dev_human_bob, a member of zzz_dev_warehouse_finance_write
2. alter role zzz_dev_human_alice: connection limit, valid until
3. add zzz_dev_human_alice to zzz_dev_analyst
4. grant SELECT on all tables in schema finance to zzz_dev_warehouse_finance_read
5. revoke TRUNCATE on all tables in schema finance from zzz_dev_warehouse_finance_read
6. remove zzz_dev_human_alice from zzz_dev_warehouse_finance_write
7. drop role zzz_dev_leftover
Warning: schema marts does not exist yet, so its grants were not planned
```

Additions come first and removals last.

## What is compared

| Declared | Compared with | Added when missing | Removed when not declared |
| --- | --- | --- | --- |
| Roles | `pg_roles` | Created | Dropped, if the name starts with the role prefix and the environment |
| Role attributes, connection limit, valid until, password | `pg_roles`, `pg_authid` | Altered | Altered |
| Memberships | `pg_auth_members` | Granted | Revoked, for declared roles |
| Privileges on the catalog | `datacl` | Granted | Revoked |
| Privileges on a schema | `nspacl` | Granted | Revoked |
| Privileges on all tables and sequences in a schema | `relacl` of each | Granted, when any table lacks one | Revoked |
| Privileges on tables and sequences created later | `pg_default_acl` | Granted | Revoked |

## What a plan leaves alone

- Roles whose name does not start with the role prefix and the environment, such as
  those of another environment, and the memberships and privileges they hold. They
  are not read, apart from their names.
- PUBLIC: it is granted to when that is declared, and never revoked from.
- The privileges an owner has on what it owns.
- A role that is not declared but owns objects, or holds privileges in another
  catalog. It is not dropped, and the plan says so.
- Schemas that are not declared, and schemas that do not exist yet. Reconcile again
  once a schema has been created.
- Catalogs other than the one the connection is to. Privileges live in a catalog, so
  each catalog is reconciled over its own connection.
- A role's settings (`config`) and its comment, once the role exists.

`make_plan(cluster, state, remove=False)` plans additions only and reports what it
would have removed as warnings.

## Passwords

Only a superuser can read stored passwords. On any other connection the passwords of
roles that already exist are not compared, and the plan says so. A password is
compared by its hash, so hash it once and keep the hash: hashing the same password
again gives a different hash, which the plan sees as a change.

## Applying

`apply_plan(plan, connection)` runs every step and commits, or rolls everything back
if one fails. `apply_plan(plan, connection, commit=False)` runs every step and then
rolls back, which proves the plan works in this cluster without changing it. The
connection must not be in autocommit mode.

The plan is refused before anything runs if a role is a member of a role, or a
schema names a table creator, that is neither declared nor in the cluster.
