---
name: readme-config
description: In this project the Configuration section of README.md always matches the Config class in api/config.py and the RoleNameConfig it builds on, in shared/role_names.py. Use whenever adding, removing, renaming or changing a setting, its environment variable, its default or its validation in either, and when reviewing such a change.
---

# The README always shows the current configuration

Erik asked on 2026-12-09 that "the config should be continuously updated on the
readme". The `# Configuration` section of `README.md` is the reference for every
setting, so it must never lag behind `api/config.py`.

## When this applies

Any change to the `Config` class in `api/config.py`, or to `RoleNameConfig` in
`shared/role_names.py`, whose settings `Config` has too, first:

- a setting is added, removed or renamed
- its environment variable or its default changes
- what it is used for changes
- the rules in the `__post_init__` of either change

## What to do

In the same change, before reporting the work as done:

1. Update the example at the top of the `# Configuration` section of `README.md`:
   one `Config(...)` call that lists every setting with its default.
2. Update the table below it. It has one row per field of `Config`, in the same
   order, with these columns: Setting, Environment variable, Default, What it does.
3. If a default changed, search `README.md`, the files in `docs/` and `example.py` for
   the old value (for example a role name that contains the old prefix) and update
   those too.

Keep the section to the example and the table. Erik removed the explanatory sentences
around them on 2026-12-09, including the ones on precedence and validation rules; do
not add prose there.

## How to check

Compare the two side by side: every field in `Config` has a row, every row has a
field, and each environment variable name and default in the table is the literal one
in the code. Say in the report that the README was updated, or that the change did
not touch `Config`.
