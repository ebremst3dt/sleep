# Reconcile

Reconciling makes the cluster match what is declared. The code is in
[reconciling/](../reconciling/).

```python
state = read_cluster_state(names=declaration.role_names, connection=connection)
plan = Plan.make(declaration=declaration, state=state)
print(plan)
apply_plan(plan=plan, connection=connection)
```

| Step | Needs a Postgres connection | What happens | Where |
| --- | --- | --- | --- |
| 1. Validate | No | The declaration is checked against itself as it is built. | `Role`, `ClusterDeclaration`, `require_role_name` |
| 2. Read | Yes, read-only | Fetch the environment's roles, and the memberships and privileges they hold now. | `read_cluster_state` |
| 3. Plan | No | Compare and list the changes needed. | `Plan.make` |
| 4. Check | No | Refuse the plan if it cannot work. | `Plan.make` |
| 5. Apply | Yes, writes | Run the changes in one transaction. | `apply_plan` |

## PostgreSQL versions

`postgres_version` in the [config](../README.md#configuration) picks the set of read
queries. `read_cluster_state` refuses a cluster of any other version. Each supported
version has a file in [reconciling/reading/](../reconciling/reading/), listed in
[postgres_versions.py](../reconciling/reading/postgres_versions.py). Only 18 is supported.

## What a plan contains

```text
Cluster db.example.com:5432
  + create role slp_local_dev_human_bob, a member of slp_local_dev_warehouse_finance_write
  ~ alter role slp_local_dev_human_alice: connection limit, valid until
  + add slp_local_dev_human_alice to slp_local_dev_analyst
  - remove slp_local_dev_human_alice from slp_local_dev_warehouse_finance_write
  - drop role slp_local_dev_leftover

  Catalog warehouse
    + grant SELECT on all tables in schema finance to slp_local_dev_warehouse_finance_read
    - revoke TRUNCATE on all tables in schema finance from slp_local_dev_warehouse_finance_read
    Warning: schema marts does not exist yet, so its grants were not planned
```

The first section is the cluster, with the changes to roles and memberships.
Indented under it comes one section for each catalog, with the schemas, grants and
revokes in it. A warning is in the section it is about.

A change starts with `+` when it adds something, with `-` when it takes something
away, and with `~` when it changes a role that stays. `plan.text(colour=True)` also
colours them for a terminal: green, red, light green for `~`, yellow for a
warning and pink for an orphaned role. The cluster's heading is blue and a
catalog's light blue.

The sections do not say the order the changes run in. Additions come first and
removals last, so the cluster's removals run after the catalog's changes;
`plan.changes` has them in running order.

A `Plan` has one field for each kind of change, in the order they run. The classes
are in [change.py](../reconciling/change.py).

| Field | Class | What it holds |
| --- | --- | --- |
| `create_roles` | `CreateRole` | The declared `Role`. |
| `alter_roles` | `AlterRole` | The declared `Role` and the `RoleAttribute`s that differ. |
| `comment_on_roles` | `CommentOnRole` | The declared `Role`. |
| `set_role_settings` | `SetRoleSettings` | The declared `Role` and the names of the settings to set. |
| `add_memberships` | `AddMembership` | The member and the role it joins. |
| `create_schemas` | `CreateSchema` | The declared `Schema`. Only with `create_schemas` in the config. |
| `grants` | `GrantPrivileges` | The grant and its `PrivilegeTarget`: the kind of object, the catalog or schema, and for default privileges the creator. |
| `revokes` | `RevokePrivileges` | The same as `GrantPrivileges`. |
| `lock_out_roles` | `LockOutRole` | The name of the undeclared role that loses `LOGIN` because it cannot be dropped. |
| `remove_memberships` | `RemoveMembership` | The member and the role it leaves. |
| `drop_roles` | `DropRole` | The name of the role. |
| `orphaned_roles` | `OrphanedRole` | The name of an undeclared role that still owns objects, and what it owns. Not a change. |
| `warnings` | `PlanWarning` | What was skipped or left alone, and why, and the catalog it is about, if any. |

Every change has a `description`, the line shown above, and `statements`, the SQL
that makes it. `plan.changes` is all of them in running order.

## What is compared

| Declared | Compared with | Added when missing | Removed when not declared |
| --- | --- | --- | --- |
| Roles | `pg_roles` | Created | Dropped, if the name starts with the cluster's [prefix](roles.md#names) |
| Role attributes, connection limit, valid until | `pg_roles` | Altered | Altered |
| Password | Not compared | Set again on every run | Left as it is |
| Comment, with `compare_role_comments` | `shobj_description` | Set | Left as it is |
| Settings, with `compare_role_settings` | `rolconfig` | Set | Left as it is |
| Memberships | `pg_auth_members` | Granted | Revoked, for declared roles |
| Schemas, with `create_schemas` | `pg_namespace` | Created, owned by the declared owner | Left as it is |
| Privileges on the catalog | `datacl` | Granted | Revoked |
| Privileges on a schema | `nspacl` | Granted | Revoked |
| Privileges on all tables and sequences in a schema | `relacl` of each | Granted, when any table lacks one | Revoked |
| Privileges on tables and sequences created later | `pg_default_acl` | Granted | Revoked |

## Memberships that end

A membership has an end date, in `member_until` of its `Role`. PostgreSQL has no
such thing: once the date has passed, a plan treats the membership as one that is not
declared. The next plan that is applied revokes it, so it can last one pulse interval
longer than its date. When applying is off for the cluster, it is never revoked.

## What a plan leaves alone

- Roles whose name does not start with the cluster's [prefix](roles.md#names), such as
  those of another platform or environment, and the memberships and privileges they hold. They
  are not read, apart from their names.
- Roles whose name starts with that prefix but breaks the
  rule for declared names, such as `slp_local_dev_Data-Team`. This library would not
  have made them, so they are not dropped and keep what they hold. Reading the
  cluster logs a warning for each.
- PUBLIC: it is granted to when that is declared, and never revoked from.
- The privileges an owner has on what it owns.
- A role that is not declared but owns objects, or holds privileges in another
  catalog. It cannot be dropped. It is locked out instead: it loses `LOGIN` and
  every membership, and keeps what it owns. See [Orphaned roles](#orphaned-roles).
- Schemas that are not declared: they are never dropped.
- Schemas that are declared and do not exist yet, unless the
  [config](../README.md#configuration) says to create them. Their pipeline is
  expected to create them; reconcile again once it has.
- The owner of a schema that exists. The declared `owner` is only used when the
  schema is created.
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

## Orphaned roles

A role that is not declared and still owns objects is orphaned: PostgreSQL refuses
to drop it, and nothing declares who its tables should belong to. The plan locks it
out and raises it in three places, so that someone decides what happens to what it
owns:

- `plan.orphaned_roles` has each role with what it owns. A caller can stop or
  notify when it is not empty.
- The plan's text has a row that starts with `!` for each, with what it owns under
  it, pink on a terminal. The row is `! orphaned role X` when the role is already
  locked, or with `remove_undeclared=False`.
- Each is logged at `WARNING`, also pink on a terminal.

```text
  ! lock role slp_local_dev_human_contractor
      sequence raw.imports_id_seq
      table raw.imports
  - remove slp_local_dev_human_contractor from slp_local_dev_warehouse_raw_read
```

What it owns in the connected catalog is listed object by object. What it owns in
another catalog is one row, `objects in catalog X`: connect to that catalog to see
them.

Once its objects are reassigned (`REASSIGN OWNED BY`) or dropped, the next plan
drops the role.
