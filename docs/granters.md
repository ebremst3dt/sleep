# Granters

This is about rolekeeper itself. The web app has [granters of its own](gui.md#granters), which are
not in the store: rolekeeper's API does not return `membership_admins`.

In the [role diagram](roles.md), a dotted arrow is an entry in the cluster's
`membership_admins`: the role may decide who is a member of the role it points at,
but gets none of its access.

```python
ClusterDeclaration(
    ...,
    roles=(Role(name=NAMES.human(name="dana"), login=True), ...),
    membership_admins={
        NAMES.human(name="dana"): (read(schema="finance"), write(schema="finance")),
    },
)
```

So `slp_local_dev_human_dana` decides who reads and writes finance, cannot read it, and has no
say over any other role.

This is not granted in PostgreSQL, where a role that can add members can always add
itself. The granter asks the application, the application checks the request, and
the application's own account runs the statement:

```python
granter, alice = NAMES.human(name="dana"), NAMES.human(name="alice")
declaration.grant_membership_statement(
    granter=granter, member=alice, role=read(schema="finance")
)
declaration.revoke_membership_statement(
    granter=granter, member=alice, role=read(schema="finance")
)
```

Both refuse a granter that is not an admin of the role. Granting is also refused
when the granter would get the access out of it: to itself, or to a role it is a
member of. The declaration also rejects a role declared as both an admin and a member of
the same role, directly or through other roles, and an admin that is not one of its
declared roles.

There are three kinds of account, from most to least powerful:

| Account | Set up by | Can do in PostgreSQL |
| --- | --- | --- |
| The application's account | a superuser, once: `CREATE ROLE ... LOGIN CREATEROLE` and `GRANT CREATE ON DATABASE ... WITH GRANT OPTION` | create roles, set passwords, change members of the roles it created |
| Granter | the application, with `membership_admins` | nothing extra; it decides through the application |
| Reader, writer, creator | the application, with `member_of` | read, write, or create schemas |

Turn on statement logging for the application's account only (a superuser runs
`ALTER ROLE ... SET log_statement = 'ddl'`). Every grant in the PostgreSQL log should
match a request the application recorded; one that does not was made outside the
application.
