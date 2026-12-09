---
name: catalog-terminology
description: In this project a PostgreSQL database is always called a "catalog", never a "database". Use whenever naming, documenting, commenting on or talking about databases in this project, including class, field, function and file names, docstrings, the README and replies to Erik.
---

# Say "catalog", not "database"

This project calls the thing PostgreSQL creates with `CREATE DATABASE` a **catalog**,
which is the SQL-standard term. Use "catalog" everywhere we choose the words:

- names of classes, fields, parameters, functions, variables and files
  (`Catalog`, `catalogs`, `create_catalog`, `create_catalog_statements`)
- docstrings, comments, error messages, the README
- explanations and summaries written to Erik

Do not write "database", "db" or "catalog (database)" in any of those.

## The exception: what PostgreSQL itself requires

PostgreSQL's own syntax and system names still say "database", and those must be written
exactly as PostgreSQL defines them:

- SQL keywords: `CREATE DATABASE`, `COMMENT ON DATABASE`, `ALTER ROLE ... IN DATABASE`,
  `CREATEDB` / `NOCREATEDB`, `GRANT ... ON DATABASE`
- system catalogs and columns: `pg_database`, `datname`, `datdba`, `rolcreatedb`
- connection parameters: `dbname`

Naming one of these in a comment or docstring, to say what a field maps to, is fine
(`# rolcreatedb`, "mirrors pg_database / CREATE DATABASE"). The prose around it still says
catalog: "CREATE DATABASE cannot run inside a transaction, so create catalogs on an
autocommit connection."
