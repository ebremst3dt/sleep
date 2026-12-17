# Reconcile

Reconciling makes the cluster match what is declared. The code is in
[reconciling/](../api/reconciling/).

Roles and memberships belong to the cluster, and schemas and privileges to one catalog, so each
has its own plan, and its own transaction. Each step is about one thing. One
[reconcile](api.md#reconciles) makes and applies them in this order:

| Step | Plan | What it does |
| --- | --- | --- |
| 1. Roles | `ClusterRolePlan.make` | Creates and alters roles, adds and removes memberships, and locks the roles that are not declared. |
| 2. Catalogs | `CatalogPlan.make`, in each declared catalog | Grants and revokes: the privileges that are declared in the catalog, on it and on its schemas. |
| 3. Cleanup | `RevokeAllPlan.make`, in each declared catalog where it is needed, then `DropRolePlan.make` | Revokes every privilege of the roles that are not declared, and drops them. |

A role that is no longer declared loses its access in the first step, whatever happens in the
catalogs. It is dropped last, because PostgreSQL refuses to drop a role that still holds
privileges in some catalog. The cleanup only connects to the catalogs where such a role has
something, which is none of them most of the time.

[reconcile.py](../api/reconciling/reconcile.py) does all of this for a cluster in the
[store](store.md). [preview.py](../api/reconciling/preview.py) makes the same plans without applying
them, for the API's [plan](api.md#plan) route. One step by hand, for a `catalog` of `cluster_declaration.catalogs` and with a
connection to it:

```python
role_names = cluster_declaration.cluster_role_declaration.role_names
catalog_state = read_catalog_state(names=role_names, connection=connection)
catalog_plan = CatalogPlan.make(
    catalog=catalog,
    catalog_state=catalog_state,
    role_names=role_names,
)
print(plans_text(plans=[catalog_plan]))
catalog_plan.apply(connection=connection)
```

| In each step | Needs a Postgres connection | What happens | Where |
| --- | --- | --- | --- |
| 1. Validate | No | The declaration is checked against itself as it is built. | `Role`, `ClusterDeclaration`, `require_role_name` |
| 2. Read | Yes, read-only | Fetch the environment's roles and memberships, or for the step of a catalog its schemas and the privileges the roles hold in it. | `read_cluster_state`, `read_catalog_state` |
| 3. Plan | No | Compare and list the changes needed. Refuse if it cannot work. | `make` of the plan |
| 4. Apply | Yes, writes | Run the changes in one transaction. | `Plan.apply` |

The declaration is loaded once for the whole reconcile, but each step reads the cluster again,
right before it changes anything. `DROP OWNED BY`, which takes the privileges back from a role that
is not declared, also drops what the role owns. An older reading could miss a table that the role
created after it.

## PostgreSQL versions

`postgres_version` in the [config](../README.md#configuration) picks the set of read
queries. Reading refuses a cluster of any other version. Each supported
version has a file in [reconciling/reading/](../api/reconciling/reading/), listed in
[postgres_versions.py](../api/reconciling/reading/postgres_versions.py). Only 18 is supported.

## What a plan contains

The plans of a cluster with one catalog, as `plans_text` in
[text.py](../api/reconciling/planning/text.py) writes them:

```text
Cluster
  + create role slp_local_dev_human_bob, a member of slp_local_dev_warehouse_finance_write
  ~ alter role slp_local_dev_human_alice: connection limit, valid until
  + add slp_local_dev_human_alice to slp_local_dev_analyst
  - lock role slp_local_dev_leftover
  - remove slp_local_dev_human_alice from slp_local_dev_warehouse_finance_write
  - drop role slp_local_dev_leftover

  Catalog warehouse
    + grant SELECT on all tables in schema finance to slp_local_dev_warehouse_finance_read
    - revoke TRUNCATE on all tables in schema finance from slp_local_dev_warehouse_finance_read
    Warning: schema marts does not exist yet, so its grants were not planned
    - revoke every privilege from slp_local_dev_leftover
```

The first section is the cluster, with the changes to roles and memberships.
Indented under it comes one section for each catalog, with the schemas, grants and
revokes in it. A warning is in the section it is about.

A change starts with `+` when it adds something, with `-` when it takes something
away, and with `~` when it changes a role that stays. `plans_text(plans=plans, colour=True)` also
colours them for a terminal: green, red, light green for `~`, yellow for a
warning and pink for an orphaned role. The cluster's heading is blue and a
catalog's light blue.

The text is in sections and not in steps: a role that is dropped is shown above the catalogs
although it is dropped after them, and what the cleanup revokes is in the section of its
catalog.

`plan.changes` has the changes in the order they run. The classes are in
[change.py](../api/reconciling/writing/change.py).

| Plan | Class | What it holds |
| --- | --- | --- |
| `ClusterRolePlan` | `CreateRole` | The declared `Role`. |
| `ClusterRolePlan` | `AlterRole` | The declared `Role` and the `RoleAttribute`s that differ. |
| `ClusterRolePlan` | `CommentOnRole` | The declared `Role`. |
| `ClusterRolePlan` | `SetRoleSettings` | The declared `Role` and the names of the settings to set. |
| `ClusterRolePlan` | `AddMembership` | The member and the role it joins. |
| `ClusterRolePlan` | `LockOutRole` | The name of the undeclared role that loses `LOGIN`. |
| `ClusterRolePlan` | `RemoveMembership` | The member and the role it leaves. |
| `CatalogPlan` | `GrantPrivileges` | The grant and its `PrivilegeTarget`: the kind of object, the catalog or schema, and for default privileges the creator. |
| `CatalogPlan` | `RevokePrivileges` | The same as `GrantPrivileges`. |
| `RevokeAllPlan` | `RevokeAllPrivileges` | The name of the undeclared role that loses every privilege in the catalog. |
| `DropRolePlan` | `DropRole` | The name of the role. |

Every change has a `description`, the line shown above, and `statements`, the SQL
that makes it. A plan also has:

| Field | What it holds |
| --- | --- |
| `catalog` | The catalog its changes are in. `None` for a `ClusterRolePlan` and a `DropRolePlan`. |
| `orphaned_roles` | Each undeclared role that still owns objects, and what it owns. |
| `warnings` | What was skipped or left alone, and why, and the catalog it is about, if any. |

## What is compared

| Declared | Compared with | Added when missing | Removed when not declared |
| --- | --- | --- | --- |
| Roles | `pg_roles` | Created | Locked and then dropped, if the name starts with the cluster's [prefix](roles.md#names) |
| Role attributes, connection limit, valid until | `pg_roles` | Altered | Altered |
| Password | Not compared | Set again on every run | Left as it is |
| Comment, with `compare_role_comments` | `shobj_description` | Set | Left as it is |
| Settings, with `compare_role_settings` | `rolconfig` | Set | Left as it is |
| Memberships | `pg_auth_members` | Granted | Revoked |
| Schemas | `pg_namespace` | Skipped, with a warning | Left as it is |
| Privileges on the catalog | `datacl` | Granted | Revoked |
| Privileges on a schema | `nspacl` | Granted | Revoked |
| Privileges on all tables and sequences in a schema | `relacl` of each | Granted, when any table lacks one | Revoked |
| Privileges on tables and sequences created later | `pg_default_acl` | Granted | Revoked |

## Memberships that end

A membership has an end date, in `member_until` of its `Role`. PostgreSQL has no
such thing: once the date has passed, a plan treats the membership as one that is not
declared. The next plan that is applied revokes it, so it can last one interval
longer than its date. When the cluster's timer is off, it stays
until someone starts a reconcile.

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
- A role that is not declared but owns objects. It is locked, so it has no `LOGIN` and no
  memberships, but it cannot be dropped and keeps what it owns. See
  [Orphaned roles](#orphaned-roles).
- A role that is not declared but holds privileges in a catalog that is not declared, or
  where the cleanup failed. It is locked, and the cleanup warns that it is not dropped.
- Schemas that are not declared: they are never dropped.
- Schemas that are declared and do not exist yet. A reconcile never creates a schema: it warns that
  the grants were not planned, and goes on with the rest. The schema's pipeline is expected to create
  it, and the next reconcile after that adds the grants.
- The owner of a schema. The declared `owner` only says whose future tables the grants cover.
- Catalogs that are not declared.
- A role's settings (`config`) and its comment, once the role exists, unless the
  [config](../README.md#configuration) says to compare them. Even then, a comment or
  setting the role has and that is not declared is left as it is.

With `remove_undeclared=False` each of the plans has additions only, and reports
what it would have removed as warnings.

A declared role that is a member of such a role, or of a role outside the
environment such as `pg_monitor`, is still a declared role: that membership is
revoked unless it is declared.

## Passwords

Only a superuser can read stored passwords, so they are never read or compared. A
role is created with its declared password, and a role that already exists gets its
declared password set again by every plan for the roles, whether or not it changed. The plan
shows that as `alter role ...: password (set on every run)`, and logs at `INFO` how
many passwords it sets this way.

That plan is therefore never empty while an existing role declares a password. A role
that declares no password keeps whatever password it has.

## Applying

`plan.apply(connection=connection)` runs every change and commits, or rolls everything back
if one fails. The connection must not be in autocommit mode.

A plan is refused before anything runs if it cannot work. `ClusterRolePlan.make` refuses a role that
is a member of one that is neither declared nor in the cluster. `CatalogPlan.make` refuses a
state that was read in another catalog than the given one. A grant to a role that does not exist, or
a table creator that does not, is refused by PostgreSQL when the plan is applied, so a plan does
not show that.

The steps are not one transaction together. If a catalog fails, the changes to the roles stay, and
new roles lack their grants in that catalog until it succeeds.

## Orphaned roles

A role that is not declared and still owns objects is orphaned: PostgreSQL refuses
to drop it, and nothing declares who its tables should belong to. `ClusterRolePlan.make` locks it
and raises it in three places, so that someone decides what happens to what it
owns:

- `plan.orphaned_roles` has each role with what it owns. A caller can stop or
  notify when it is not empty.
- The text has a row that starts with `!` for each, with what it owns under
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
another catalog is one row, `objects in catalog X`. A reconcile is connected to the catalog
`postgres` for the roles, so there the objects are in the cleanup, which has the role in its
`orphaned_roles` too, with what it owns in each declared catalog.

Once its objects are reassigned (`REASSIGN OWNED BY`) or dropped, the next reconcile
drops the role.
