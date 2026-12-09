---
name: docstrings
description: In this project a docstring is written only when it tells the reader something the name and signature do not; simple classes and functions get none. Use whenever writing or editing Python classes, functions or methods here, and when reviewing docstrings.
---

# Docstrings only where they earn their place

Do not put a docstring on everything. Erik wants a docstring only when it tells the
reader something they could not get from the name, the parameters and the type hints.

## No docstring

Leave it out when it would only restate the name or signature:

- `def require_unique_names(kind, names) -> None` needs no "Raise ValueError if any name
  occurs more than once."
- `class Schema` needs no "A PostgreSQL schema."
- `def drop_statement(...)` needs no "Statement that drops the schema."

Also leave it out for small private helpers, `__post_init__`, and anything a reader
understands at a glance.

## Write a docstring

Write one when there is something a caller would otherwise get wrong or have to look up:

- a requirement on how the result is used ("CREATE DATABASE cannot run inside a
  transaction, so execute these on an autocommit connection")
- a surprising effect or default ("With cascade, everything in the schema is dropped
  with it")
- when an argument is required, or what it is used for ("A connection is required when
  the role has a plain-text password")
- what is left out or assumed ("without its schemas")
- a term or mapping the reader may not know ("Catalog is the SQL-standard name;
  PostgreSQL's own syntax says DATABASE")
- the PostgreSQL equivalent of a class or enum, which the `postgres-equivalent` skill
  requires as the first sentence of its docstring ("GRANT ... ON SCHEMA: a privilege
  on the schema itself, not on its tables")

## How to write it

- Go straight to the non-obvious part. Do not open with a line that repeats the name
  ("Statements that create the role.") just to have a summary line.
- Keep it to the one or two sentences that carry the information.
- Do not list parameters or return types that the signature already shows.

When editing existing code, remove docstrings that fail this test.
