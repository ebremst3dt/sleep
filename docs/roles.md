# How roles inherit from each other

Everything here is a plain PostgreSQL role. A role gets everything the roles in its
`member_of` have, added together; nothing ever takes access away.

PostgreSQL has no read or write level of its own, so every schema gets two roles
that stand for them ([schema_roles.py](../schema_roles.py)). Give a role access to a
schema by making it a member of one of those.

By default nothing here creates a schema; it only creates roles and grants them
privileges. Schemas and tables are created by a member of the catalog's create role,
such as the `zzz_dev_serviceacc_pipeline` service account, which is not a superuser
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
        alice(["zzz_dev_human_alice (login)"])
        bob(["zzz_dev_human_bob (login)"])
        carol(["zzz_dev_human_carol (login)"])
        pipeline(["zzz_dev_serviceacc_pipeline (login)"])
        dana(["zzz_dev_human_dana (login)"])
        senior_analyst["zzz_dev_senior_analyst"]
        analyst["zzz_dev_analyst"]
        engineer["zzz_dev_engineer"]
        employee["zzz_dev_employee"]
    end

    subgraph catalog["Catalog warehouse"]
        create["zzz_dev_warehouse_create<br/>CREATE: may create schemas"]
    end

    subgraph raw["Schema warehouse.raw"]
        raw_write["zzz_dev_warehouse_raw_write<br/>INSERT, UPDATE, DELETE"]
        raw_read["zzz_dev_warehouse_raw_read<br/>USAGE, SELECT"]
        raw_write --> raw_read
    end

    subgraph marts["Schema warehouse.marts"]
        marts_write["zzz_dev_warehouse_marts_write<br/>INSERT, UPDATE, DELETE"]
        marts_read["zzz_dev_warehouse_marts_read<br/>USAGE, SELECT"]
        marts_write --> marts_read
    end

    subgraph finance["Schema warehouse.finance"]
        finance_write["zzz_dev_warehouse_finance_write<br/>INSERT, UPDATE, DELETE"]
        finance_read["zzz_dev_warehouse_finance_read<br/>USAGE, SELECT"]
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
Role(ANALYST, member_of=(EMPLOYEE, read("finance")))
Role(NAMES.human("alice"), login=True, member_of=(SENIOR_ANALYST, read("raw")))
```

Role names are never plain strings: `Role` refuses anything that is not a
`RoleName`. A declared name may only have lowercase letters, digits and underscores,
starting with a letter and at most 63 bytes long. `RoleNames` checks that when it
builds a name, and `Cluster`, `Catalog` and `Schema` check it for every name they are
given, with `require_role_name`.

How names are built comes from the [configuration](../README.md#configuration). The config is
given once, to a `RoleNames` object that builds every name, and to the cluster,
which checks them. The names below are with the default settings.

| Kind | Built with | Name |
| --- | --- | --- |
| A person | `names.human("alice")` | `zzz_dev_human_alice` |
| A program | `names.service_account("pipeline")` | `zzz_dev_serviceacc_pipeline` |
| A team, or any role that cannot log in | `names.group("analyst")` | `zzz_dev_analyst` |
| A schema's read or write role | `names.schema("warehouse", "finance", RoleType.READ)` | `zzz_dev_warehouse_finance_read` |
| A catalog's create role | `names.catalog_create("warehouse")` | `zzz_dev_warehouse_create` |

A `Cluster` refuses a role whose name does not start with the prefix and the
environment, a role that can log in without one of the two slugs, and a group with
one. So in `pg_roles` everything from this library starts with `zzz_dev_`, and the
next word says whether it is a person or a program.

`read("finance")` is the example's shorthand for
the schema role name in the table above.

The arrow inside each schema is fixed: write is a member of read. That is why a
member of the write role can also read.

Reading the diagram for each login:

| Role | warehouse.raw | warehouse.marts | warehouse.finance |
| --- | --- | --- | --- |
| zzz_dev_human_alice | read (direct) | read (through employee) | write (through senior_analyst) |
| zzz_dev_human_bob | read (through engineer) | write (through engineer) | none |
| zzz_dev_human_carol | none | read (through employee) | read (through analyst) |
| zzz_dev_serviceacc_pipeline | owns it | owns it | owns it |

The pipeline has no arrow to a schema role. It created the three schemas, so it owns
them and their tables, and an owner needs no grant.

## Looking up one role

`access_tree(cluster, role)` in [visualization/access.py](../visualization/access.py)
draws the same thing from one role's point of view, and
`Cluster.effective_roles(role)` gives every role it ends up being a member of.
`python3 example.py zzz_dev_human_alice` prints the tree and what that means per schema:

```text
zzz_dev_human_alice (login)
├── zzz_dev_senior_analyst
│   ├── zzz_dev_analyst
│   │   ├── zzz_dev_employee
│   │   │   └── zzz_dev_warehouse_marts_read
│   │   └── zzz_dev_warehouse_finance_read
│   └── zzz_dev_warehouse_finance_write
│       └── zzz_dev_warehouse_finance_read
└── zzz_dev_warehouse_raw_read

Ends up with:
    warehouse.raw: read
    warehouse.marts: read
    warehouse.finance: write
```
