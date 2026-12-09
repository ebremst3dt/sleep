---
name: python-ruff-pyright
description: Erik's Python code must pass ruff (lint and format) and pyright with zero errors. Use whenever writing, editing, refactoring or reviewing Python files, before reporting the work as done.
---

# Python must pass ruff and pyright

Any Python you write or change for Erik has to be clean under ruff and pyright. Run the
checks yourself before saying the work is done, and report the result.

## Checks

Run from the project root, on the whole project (a change in one file can break types in
another):

```sh
ruff format .
ruff check .
pyright .
```

All three must finish clean: no files left to reformat, "All checks passed!", and
"0 errors" from pyright.

- Use the project's own configuration (`pyproject.toml`, `ruff.toml`,
  `pyrightconfig.json`) when it exists. With no configuration, the tool defaults apply,
  including ruff's 88-character line length.
- If `pyright` is not on the PATH, run it with `uvx pyright`. Point it at the interpreter
  that has the project's dependencies, otherwise every third-party import is reported as
  unresolved: `uvx pyright --pythonpath "$(pyenv which python3)" .` (or the project's
  virtualenv python).
- `ruff check --fix` is fine for mechanical fixes such as import sorting.

## Fixing findings

Fix the code so the finding goes away. Do not silence it with `# type: ignore`,
`# noqa`, `cast`, `Any`, or by loosening the configuration, unless Erik agrees to it for
that specific case.

Write code that type-checks from the start:

- Annotate every function parameter and return type.
- Narrow `X | None` before using it.
- `psycopg.sql.SQL(...)` only accepts a `LiteralString`. Passing a `str` variable or an
  enum member fails pyright. Annotate helper parameters as `typing.LiteralString`, or map
  enum members to prebuilt `sql.SQL("...")` objects in a dict.

## Housekeeping

Keep `.ruff_cache/` in `.gitignore`.
