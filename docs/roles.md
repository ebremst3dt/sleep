# How roles inherit from each other

Everything here is a plain PostgreSQL role. A role gets everything the roles in its
`member_of` have, added together; nothing ever takes access away.

PostgreSQL has no read or write level of its own, so every schema gets two roles
that stand for them ([schema_roles.py](../schema_roles.py)). Give a role access to a
schema by making it a member of one of those.

By default nothing here creates a schema; it only creates roles and grants them
privileges. Schemas and tables are created by a member of the catalog's create role,
such as the `slp_local_dev_serviceacc_pipeline` service account, which is not a superuser
and owns what it creates. With `create_schemas` in the
[configuration](../README.md#configuration), a plan creates a declared schema that is
missing, owned by the schema's declared `owner`.
Tables created later are covered only if their creator is the schema's `owner` or is
listed in its `table_creators`, because PostgreSQL grants on future tables per
creating role.

The diagram shows the cluster built in [example.py](../example.py). An arrow means
"is a member of", so access flows along the arrows: follow them from a role to see
what it can reach.

```mermaid
flowchart LR
    subgraph application["Roles from the application"]
        alice(["slp_local_dev_human_alice (login)"])
        bob(["slp_local_dev_human_bob (login)"])
        carol(["slp_local_dev_human_carol (login)"])
        pipeline(["slp_local_dev_serviceacc_pipeline (login)"])
        dana(["slp_local_dev_human_dana (login)"])
        senior_analyst["slp_local_dev_senior_analyst"]
        analyst["slp_local_dev_analyst"]
        engineer["slp_local_dev_engineer"]
        employee["slp_local_dev_employee"]
    end

    subgraph catalog["Catalog warehouse"]
        create["slp_local_dev_warehouse_create<br/>CREATE: may create schemas"]
    end

    subgraph raw["Schema warehouse.raw"]
        raw_write["slp_local_dev_warehouse_raw_write<br/>INSERT, UPDATE, DELETE"]
        raw_read["slp_local_dev_warehouse_raw_read<br/>USAGE, SELECT"]
        raw_write --> raw_read
    end

    subgraph marts["Schema warehouse.marts"]
        marts_write["slp_local_dev_warehouse_marts_write<br/>INSERT, UPDATE, DELETE"]
        marts_read["slp_local_dev_warehouse_marts_read<br/>USAGE, SELECT"]
        marts_write --> marts_read
    end

    subgraph finance["Schema warehouse.finance"]
        finance_write["slp_local_dev_warehouse_finance_write<br/>INSERT, UPDATE, DELETE"]
        finance_read["slp_local_dev_warehouse_finance_read<br/>USAGE, SELECT"]
        finance_write --> finance_read
    end

    alice --> senior_analyst --> analyst --> employee
    carol --> analyst
    bob --> engineer --> employee

    employee --> marts_read
    analyst --> finance_read
    senior_analyst --> finance_write
    engineer --> raw_read
    engineer --> marts_write
    alice --> raw_read
    pipeline --> create
    dana -. may grant .-> finance_read
    dana -. may grant .-> finance_write
```

Every arrow is one entry in a role's `member_of`:

```python
ending(role=Role(name=ANALYST, member_of=(EMPLOYEE, read(schema="finance"))))
ending(
    role=Role(
        name=NAMES.human(name="alice"),
        login=True,
        member_of=(SENIOR_ANALYST, read(schema="raw")),
    )
)
```

Each of them also [ends](reconcile.md#memberships-that-end): `ending`, in [example.py](../example.py),
fills in `member_until`. Only a schema's write role is in its read role without an end.

## Names

Role names are never plain strings: `Role` refuses anything that is not a
`RoleName`. A declared name may only have lowercase letters, digits and underscores,
starting with a letter and at most 63 bytes long. `RoleNames` checks that when it
builds a name, and `ClusterDeclaration`, `Catalog` and `Schema` check it for every name they are
given, with `require_role_name`.

Every name is built from the same parts:

```text
<platform's short name>_<cluster>_<environment>_<human or serviceacc>_<name>
```

A role that cannot log in has neither `human` nor `serviceacc`. The first three parts are
the prefix that every role of one cluster and environment has. A [plan](reconcile.md)
never touches a role without it.

The cluster is its name in the [store](store.md), and the rest comes from the
[configuration](../README.md#configuration). Both are given once, to a `RoleNames` object
that builds every name. The short name and the cluster's name can only have lowercase
letters and digits, so that the prefix of one cluster is never read as that of another.

PostgreSQL allows 63 characters for a role name, and cuts off the rest of a longer one. A longer
name is therefore refused, and so is a short name of more than 8 characters or a cluster's of
more than 16, to leave room for the rest.

The names below are with the default settings, for the cluster `local`.

| Kind | Built with | Name |
| --- | --- | --- |
| A person | `names.human("alice")` | `slp_local_dev_human_alice` |
| A program | `names.service_account("pipeline")` | `slp_local_dev_serviceacc_pipeline` |
| A team, or any role that cannot log in | `names.group("analyst")` | `slp_local_dev_analyst` |
| A schema's read or write role | `names.schema("warehouse", "finance", RoleType.READ)` | `slp_local_dev_warehouse_finance_read` |
| A catalog's create role | `names.catalog_create("warehouse")` | `slp_local_dev_warehouse_create` |

A `ClusterDeclaration` refuses a role whose name does not start with its prefix, a role that can log in without one of the two slugs, and a group with
one. So in `pg_roles` everything declared for this cluster starts with `slp_local_dev_`, and the
next word says whether it is a person or a program.

## Reading the diagram

`read("finance")` is the example's shorthand for
the schema role name in the table above.

The arrow inside each schema is fixed: write is a member of read. That is why a
member of the write role can also read.

Reading the diagram for each login:

| Role | warehouse.raw | warehouse.marts | warehouse.finance |
| --- | --- | --- | --- |
| slp_local_dev_human_alice | read (direct) | read (through employee) | write (through senior_analyst) |
| slp_local_dev_human_bob | read (through engineer) | write (through engineer) | none |
| slp_local_dev_human_carol | none | read (through employee) | read (through analyst) |
| slp_local_dev_serviceacc_pipeline | owns it | owns it | owns it |

The pipeline has no arrow to a schema role. It created the three schemas, so it owns
them and their tables, and an owner needs no grant.

## Looking up one role

`access_tree(declaration, role)` in [visualization/access.py](../visualization/access.py)
draws the same thing from one role's point of view, and
`ClusterDeclaration.effective_roles(role)` gives every role it ends up being a member of.
`python3 example.py slp_local_dev_human_alice` prints the tree and what that means per schema:

```text
slp_local_dev_human_alice (login)
├── slp_local_dev_senior_analyst
│   ├── slp_local_dev_analyst
│   │   ├── slp_local_dev_employee
│   │   │   └── slp_local_dev_warehouse_marts_read
│   │   └── slp_local_dev_warehouse_finance_read
│   └── slp_local_dev_warehouse_finance_write
│       └── slp_local_dev_warehouse_finance_read
└── slp_local_dev_warehouse_raw_read

Ends up with:
    warehouse.raw: read
    warehouse.marts: read
    warehouse.finance: write
```
