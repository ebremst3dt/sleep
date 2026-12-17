---
name: postgres-equivalent
description: In this project, outside gui/, every concept (class, enum, enum member, dataclass field, type alias) carries a comment that names its PostgreSQL equivalent, or says that it has none. Use whenever adding or editing a class, enum, field or type alias here, and when reviewing code in this project.
---

# Every concept names its PostgreSQL equivalent

This library describes PostgreSQL objects in Python. A reader must be able to see, at
the place a concept is defined, what it is in PostgreSQL. Erik asked for this on
2026-12-09: "every concept here needs to have a comment explaining its postgres
equivalent".

## Not in gui/

The backend of PomeGrant, `gui/server`, is an application and describes no PostgreSQL
objects, so almost nothing in it has an equivalent. Erik said on 2026-12-16 that it does
not need to say so. Do not write "No PostgreSQL equivalent" there. Its classes follow only
the `docstrings` skill.

## What counts as a concept

- a class or dataclass
- an enum, and each member whose meaning is not obvious from its keyword
- each dataclass field
- a type alias such as `RoleName`

Functions and methods are not covered by this skill; they follow the `docstrings` skill.

## What the comment says

Name the PostgreSQL thing the reader would search the documentation for: the
statement, the clause or keyword, or the system catalog column. Add a few plain words
when the keyword alone does not say what it does.

```python
login: bool = False  # LOGIN / NOLOGIN
# AUTHORIZATION in CREATE SCHEMA. None = the role running the statement.
owner: RoleName | None = None
# TO PUBLIC: every role that can connect, now and in future.
public: bool = False
```

When the Python name differs from PostgreSQL's, the comment is what connects them
(`create_catalog` is `CREATEDB`, `Catalog` is `DATABASE`).

## When there is no equivalent

Say so, and say how it is provided instead. Never leave the comment out.

```python
# No PostgreSQL equivalent: the application checks it and runs the change itself.
admin_of: tuple[RoleName, ...] = ()
```

## Where it goes

- On a field: a trailing comment if the line stays within 88 characters, otherwise a
  comment on the line above.
- On a class or enum: the first sentence of its docstring. This is a reason to write a
  docstring under the `docstrings` skill, which otherwise leaves simple classes without
  one.
- A field with a column in the system catalog has the column in parentheses after the
  SQL syntax: `# LOGIN / NOLOGIN (rolcanlogin): may connect.`

## Wording

Follow `catalog-terminology`: write "catalog" in the explanation, and `DATABASE` only
as the PostgreSQL keyword it is.

When editing existing code, add the comment to any concept that lacks one.
