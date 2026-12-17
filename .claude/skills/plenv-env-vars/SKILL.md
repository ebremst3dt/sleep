---
name: plenv-env-vars
description: In this project environment variables are read with the plenv library (env_var, env_var_int, env_var_bool, env_var_path and so on), never with os.environ, os.getenv or hand-written helpers around them. Use whenever adding or changing a setting, reading an environment variable, or reviewing code that does, in api/config.py, shared/role_names.py, gui/server/settings.py or anywhere else in Python here.
---

# Environment variables are read with plenv

Erik said on 2026-12-16, about small helpers around `os.environ` in
`gui/server/settings.py`: "This kind of stuff is not good. When it comes to environment
variables, we already have the plenv library for this."

Do not write this:

```python
def _text(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _required(name: str) -> str:
    value = _text(name)
    if not value:
        raise ValueError(f"{name} must be set")
    return value
```

Write this, where the variable is used:

```python
from plenv import env_var, env_var_int

schema = env_var("POME_SCHEMA", default="zzz_gui", required=True)
client_id = env_var("POME_OIDC_CLIENT_ID", required=True)
reader_role = env_var("POME_OIDC_READER_ROLE", should_print_unset=False)
```

## Which function

| Value | Function |
| --- | --- |
| text | `env_var` |
| `true` or `false` | `env_var_bool` |
| number | `env_var_int`, `env_var_float` |
| path | `env_var_path`, with `must_exist=True` when it has to be there |
| address | `env_var_url` |
| one of a few words | `env_var_enum` |
| time zone | `env_var_tz` |
| length of time | `env_var_duration` |
| log level | `env_var_log_level` |
| list | `env_var_list` |
| connection string | `env_var_dsn` |
| password or key | `env_var_secret` |
| anything else | `env_var_custom(name, parser)` with the type's own constructor |

Look in plenv before writing a parser. Its README has every function.

## How it behaves

- A variable that is empty counts as not set.
- Without `required=True` the type is `X | None`, also when there is a default. With a
  default and `required=True` the type is `X` and it never raises for being unset.
- For a variable that may be left out, pass `should_print_unset=False`. Otherwise plenv
  prints a line each time.
- A value that cannot be parsed raises `ValueError`.

## What is not plenv's

- A rule about the value, such as the highest number allowed. It belongs in
  `__post_init__` of the class that holds the setting, like in `Config`.
- A secret in a file that a `..._FILE` variable names. plenv reads the variable and not
  the file, so read the path with `env_var_path` and then the file.

Rolekeeper's variables start with `RK_`, and those of the GUI, PomeGrant, with `POME_`. A
change to `Config` also follows the `readme-config` skill, and a variable of the GUI is
added to `docs/setup.md`.

## Installing it

plenv is not on PyPI. It is in the Artifactory that `gui/requirements.txt` names, where
the published version is `1.0.0`.
