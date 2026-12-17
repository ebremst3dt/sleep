# Pome notation

Roles and what they may do, as text. [The GUI](gui.md) exports and imports it, and its snapshots
are written in it. Anyone can write a [request](#requests) in it. In the app, press `p` for the short version of this page.

```pome
--cluster local

--role employee
  -r warehouse_marts:2027-06-30

--role analyst
  -p employee:2027-06-30
  -r warehouse_finance:2027-06-30

--role human_alice --id SE2321000016-AB12
  -p analyst:2027-06-30
  -rw warehouse_raw:2027-06-30

--role human_eva --id SE2321000016-CD34 -L 5 --password-exp 2027-01-31 --comment "consultant"
  -p analyst:2027-01-31
  -g analyst:2027-06-30
  -c *

--role serviceacc_loader -L 20 --comment "loads raw every night"
  -c warehouse:2027-06-30
```

Alice is an analyst until the end of June, so she also gets what `analyst` and `employee` have.
She can write in the schema `raw` of the catalog `warehouse` for as long.

## Flags

Everything is a flag with a value after it. A flag belongs to the closest `--role` above it, and
a role to the closest `--cluster`.

### A role

| Flag | Meaning |
| --- | --- |
| `--cluster local` | The roles after it are in this cluster. |
| `--role analyst` | A role, without the part of its [name](roles.md#names) that is the same for the whole cluster. The whole name works too. |
| `--id SE2321000016-AB12` | Whose role it is: their HSA-ID, in upper or lower case. They do not have to have logged in yet. Only for a role that can log in. |
| `-L 5` or `--connection-limit 5` | At most 5 connections at once. Without it there is no limit. |
| `--password-exp 2027-01-31` | The last day its password works. Without it the password does not expire. |
| `--comment "text"` | A comment. |

The name says what kind of role it is. `human_` starts the name of a person's role and
`serviceacc_` that of a program's, and those can log in. No other role can.

### What it gets

| Flag | Meaning |
| --- | --- |
| `-p analyst` or `--parent analyst` | A parent role: it gets everything that `analyst` has. |
| `-r warehouse_raw` or `--read warehouse_raw` | Read the schema `raw` in the catalog `warehouse`. |
| `-rw warehouse_raw` or `--read-write warehouse_raw` | Read and write in it. |
| `-c warehouse` or `--create warehouse` | Create schemas in the catalog `warehouse`. |
| `-c *` or `--create *` | Create catalogs, and schemas in them. |
| `-g analyst` or `--granter analyst` | [Granter](gui.md#granters): whoever the role belongs to adds people to `analyst` in the app, and removes them. It does not give what `analyst` has. Only for a role that can log in. For a schema, name its role, such as `-g warehouse_raw_read`. |

After the name comes a `:` and the last day, as in `-r warehouse_raw:2027-06-30`. Every `-p`, `-r`,
`-rw`, `-c` and `-g` must have one, but for `-c *`, which cannot. How far ahead it can be is
[limited](gui.md#how-long-access-can-last).

## How it is written

- **Spaces and new lines mean nothing.** A small role fits on one line:

  ```pome
  --cluster local
  --role human_bob --id SE2321000016-EF56 -p analyst:2027-06-30
  ```

- **Short and long flags mean the same**, and one text can have both. An export and a snapshot always have
  the short ones.

  ```pome
  --cluster local
  --role human_bob --parent analyst:2027-06-30 --read-write warehouse_raw:2027-06-30
  ```

- **`#` starts a comment**, to the end of the line. An export has a key to the flags at the top,
  written as comments.
- **Quotes** are needed around a value with a space, a `"` or a `#` in it, or that starts with a
  `-`. Inside them, `\"` is a quote, `\\` a backslash and `\n` a new line.
- **The last day is included.** It ends at midnight, in the time zone that
  [`POME_TIME_ZONE`](setup.md#variables-of-the-gui) names. An end at another time is written
  `2027-06-30T15:30`, or `2027-06-30T15:30Z` in UTC.
- **The order does not matter.** A role can have a parent that comes further down.

## Requests

Anyone can write what they want to ask for in Pome notation, at the checkout in the app, or with the button Advanced under Roles. It is put in
their [cart](gui.md#requests), and submitted and reviewed as any other request:

```pome
--cluster local
--role human_alice
  -r warehouse_raw:2027-06-30
```

- **What is not written stays.** To ask for something to be taken away, write `remove` where the last
  day would be. It can follow `-p`, `-r`, `-rw` and `-c`:

  ```pome
  --cluster local
  --role human_alice
    -p analyst:remove
    -rw warehouse_raw:remove
    -r warehouse_raw:2027-06-30
  ```

  Here Alice leaves `analyst`, and can only read `warehouse_raw` instead of writing in it. Only what
  the role has itself can be removed. What it has through another role goes with that one.
- A role that does not exist is asked for as a new one.
- What the role already has until the same day is left out.
- `--id`, `-L`, `--password-exp`, `--comment` and `-g` cannot be asked for, and `-c *` only for a new
  role. An admin sets them.
- It is checked while it is written: the wrong lines are marked, with what is wrong, and otherwise what
  it asks for is shown.
- If anything is wrong, nothing is put in the cart, and the problems are shown with their lines.
- What the cart already says of the same membership is replaced, and the rest of the cart stays.

## Import and restore

Both are for admins, under Admin. Both first show what would change. The text is checked as an import
while it is written, and the wrong lines are marked.

| | Roles in the text | Other roles in its clusters | Something in it does not exist |
| --- | --- | --- | --- |
| **Import** | become exactly what it says | are left alone | Nothing is saved. The problems are shown, with their lines. |
| **Restore** | become exactly what it says | **are deleted** | It is left out, with a note. |

"Exactly" means that a role loses what is not written: a role that has `-r warehouse_raw` now,
and not in the text, can no longer read it. The same goes for `--id` and `-g`. That is why `:remove` is refused here: what else the
role has would go too. So the easiest way to
change many roles is to export them, edit the text and import it.

Without a last day nothing is saved by either, because every membership ends. A snapshot from
before that rule can have some without: download it, add them, and restore it from the text.

Clusters that are not in the text are never changed.

## What is not in it

- **Passwords.** A role that is new, or comes back, has none.
- **What the app does not edit**, such as superuser. An import never gives it and never takes it
  away.
- **Catalogs and schemas**, and what is granted on them. The [roles that give access](roles.md)
  to them, such as `warehouse_raw_read`, come with them. They are only written when someone has
  changed them, and are never deleted.

## The code

It is in [gui/server/pome_notation/](../gui/server/pome_notation): `parse.py` and `writing.py` are the notation,
`changes.py` finds what a text would change, and `cart.py` what it asks for in a request. Its tests are in [tests/pome_notation/](../tests/pome_notation):

```sh
uv pip install --system --native-tls -r gui/requirements.txt pytest
python -m pytest
```
