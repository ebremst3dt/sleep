# Reconcile

Reconciling makes the cluster match what is declared. The code is in
[reconcile/](../reconcile/).

```python
state = read_cluster_state(config, connection)
plan = Plan.make(cluster, state)
print(plan)
apply_plan(plan, connection)
```

| Step | Needs a Postgres connection | What happens | Where |
| --- | --- | --- | --- |
| 1. Validate | No | The declaration is checked against itself as it is built. | `Role`, `Cluster`, `require_role_name` |
| 2. Read | Yes, read-only | Fetch the environment's roles, and the memberships and privileges they hold now. | `read_cluster_state` |
| 3. Plan | No | Compare and list the changes needed. | `Plan.make` |
| 4. Check | No | Refuse the plan if it cannot work. | `Plan.make` |
| 5. Apply | Yes, writes | Run the changes in one transaction. | `apply_plan` |

## PostgreSQL versions

`postgres_version` in the [config](../README.md#configuration) picks the set of read
queries. `read_cluster_state` refuses a cluster of any other version. Each supported
version has a file in [reconcile/read/](../reconcile/read/), listed in
[versions.py](../reconcile/read/versions.py). Only 18 is supported.

## What a plan contains

```text
Cluster db.example.com:5432
  + 1. create role zzz_dev_human_bob, a member of zzz_dev_warehouse_finance_write
  ~ 2. alter role zzz_dev_human_alice: connection limit, valid until
  + 3. add zzz_dev_human_alice to zzz_dev_analyst
  - 6. remove zzz_dev_human_alice from zzz_dev_warehouse_finance_write
  - 7. drop role zzz_dev_leftover

Catalog warehouse
  + 4. grant SELECT on all tables in schema finance to zzz_dev_warehouse_finance_read
  - 5. revoke TRUNCATE on all tables in schema finance from zzz_dev_warehouse_finance_read
  Warning: schema marts does not exist yet, so its grants were not planned
```

The first section is the cluster, with the changes to roles and memberships. Then
comes one section for each catalog, with the grants and revokes in it. A warning is
in the section it is about.

A change starts with `+` when it adds something, with `-` when it takes something
away, and with `~` when it changes a role that stays. `plan.text(colour=True)` also
colours them for a terminal: green, red, and yellow for a warning.

The numbers are the order the changes run in. Additions come first and removals
last, so the cluster's removals run after the catalog's changes.

A `Plan` has one field for each kind of change, in the order they run. The classes
are in [change.py](../reconcile/change.py).

| Field | Class | What it holds |
| --- | --- | --- |
| `create_roles` | `CreateRole` | The declared `Role`. |
| `alter_roles` | `AlterRole` | The declared `Role` and the `RoleAttribute`s that differ. |
| `comment_on_roles` | `CommentOnRole` | The declared `Role`. |
| `set_role_settings` | `SetRoleSettings` | The declared `Role` and the names of the settings to set. |
| `add_memberships` | `AddMembership` | The member and the role it joins. |
| `grants` | `GrantPrivileges` | The grant and its `PrivilegeTarget`: the kind of object, the catalog or schema, and for default privileges the creator. |
| `revokes` | `RevokePrivileges` | The same as `GrantPrivileges`. |
| `remove_memberships` | `RemoveMembership` | The member and the role it leaves. |
| `drop_roles` | `DropRole` | The name of the role. |
| `warnings` | `PlanWarning` | What was skipped or left alone, and why, and the catalog it is about, if any. |

Every change has a `description`, the line shown above, and `statements`, the SQL
that makes it. `plan.changes` is all of them in running order.

## What is compared

| Declared | Compared with | Added when missing | Removed when not declared |
| --- | --- | --- | --- |
| Roles | `pg_roles` | Created | Dropped, if the name starts with the role prefix and the environment |
| Role attributes, connection limit, valid until | `pg_roles` | Altered | Altered |
| Password | Not compared | Set again on every run | Left as it is |
| Comment, with `compare_role_comments` | `shobj_description` | Set | Left as it is |
| Settings, with `compare_role_settings` | `rolconfig` | Set | Left as it is |
| Memberships | `pg_auth_members` | Granted | Revoked, for declared roles |
| Privileges on the catalog | `datacl` | Granted | Revoked |
| Privileges on a schema | `nspacl` | Granted | Revoked |
| Privileges on all tables and sequences in a schema | `relacl` of each | Granted, when any table lacks one | Revoked |
| Privileges on tables and sequences created later | `pg_default_acl` | Granted | Revoked |

## What a plan leaves alone

- Roles whose name does not start with the role prefix and the environment, such as
  those of another environment, and the memberships and privileges they hold. They
  are not read, apart from their names.
- Roles whose name starts with the role prefix and the environment but breaks the
  rule for declared names, such as `zzz_dev_Data-Team`. This library would not
  have made them, so they are not dropped and keep what they hold. Reading the
  cluster logs a warning for each.
- PUBLIC: it is granted to when that is declared, and never revoked from.
- The privileges an owner has on what it owns.
- A role that is not declared but owns objects, or holds privileges in another
  catalog. It is not dropped, and the plan says so.
- Schemas that are not declared, and schemas that do not exist yet. Reconcile again
  once a schema has been created.
- Catalogs other than the one the connection is to. Privileges live in a catalog, so
  each catalog is reconciled over its own connection.
- A role's settings (`config`) and its comment, once the role exists, unless the
  [config](../README.md#configuration) says to compare them. Even then, a comment or
  setting the role has and that is not declared is left as it is.

`Plan.make(cluster, state, remove_undeclared=False)` plans additions only and
reports what it would have removed as warnings.

A declared role that is a member of such a role, or of a role outside the
environment such as `pg_monitor`, is still a declared role: that membership is
revoked unless it is declared.

## Passwords

Only a superuser can read stored passwords, so they are never read or compared. A
role is created with its declared password, and a role that already exists gets its
declared password set again by every plan, whether or not it changed. The plan
shows that as `alter role ...: password (set on every run)`, and logs at `INFO` how
many passwords it sets this way.

A plan is therefore never empty while an existing role declares a password. A role
that declares no password keeps whatever password it has.

## Applying

`apply_plan(plan, connection)` runs every change and commits, or rolls everything back
if one fails. `apply_plan(plan, connection, dry_run=True)` runs every change and then
rolls back, which proves the plan works in this cluster without changing it. The
connection must not be in autocommit mode.

The plan is refused before anything runs if a role is a member of a role, or a
schema names a table creator, that is neither declared nor in the cluster. It is
also refused if privileges are declared and the connection is to a catalog that is
not one of the declared ones, since none of them could be planned.
