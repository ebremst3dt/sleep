# GUI

The GUI is the web app for rolekeeper, in [gui/](../gui). It calls itself PomeGrant; its
image is rolekeeper-gui. It edits what is declared; the
[API](api.md#how-an-edit-reaches-a-cluster) describes how an edit reaches a cluster.

It is an image of its own: a Svelte app in `gui/web`, and a small FastAPI server in
`gui/server` that serves it, checks who is logged in and forwards calls to rolekeeper's
API. That API has no login of its own, so it must only be reachable from PomeGrant.

## Who may do what

Everyone who can log in sees the declared roles, and asks for changes with a
[request](#requests). A [granter](#granters) also decides who has certain roles. An admin also decides requests, saves roles without one, and
deletes roles, says [whose a role is](#people) and has the [snapshots](#snapshots).

The admins are the people in a secret file, `POME_ADMINS_FILE`. It has one HSA-ID per
line, or several with commas between them; what follows a `#` is a comment, and upper and
lower case are the same:

```
SE2321000016-AB12  # Ada
SE2321000016-CD34
```

The file is read again for each call, so someone who is taken off it is no longer an
admin, without a restart. If it cannot be read, nobody is an admin.

The GUI only edits what readers and writers need: access, parent roles, whether the role can
log in and [create catalogs](#creating-catalogs-and-schemas), its connection limit, until when its password is valid, and its comment. The
server refuses a change to anything else: superuser, inherit, create roles,
replication, bypass row-level security and settings. A role that has one of
these in its declaration keeps it.

## Access

A role's access is set per schema, to none, read or write, and per catalog, to
whether it may create schemas. Each choice is a membership in one of the
[schema roles](roles.md), which the GUI finds by their names: `..._read` and
`..._write` where the second is a member of the first, and `..._create`. What the role
gets through its parent roles is shown next to each choice.

Each membership has its own last day. The membership ends when that day is over, at the
next [reconcile](reconcile.md#memberships-that-end). Every membership must have one, also when an
admin saves or imports it, and rolekeeper does not save one without. Only a schema's write role is
in its read role for as long as both exist.

## People

Someone who logs in for the first time is saved as a person, with the HSA-ID and the name that
the login has, and when they first and last logged in. An admin can tie roles that can log in to a person, under People: several for
one person, in one cluster or in many. A role is tied to at most one person.

It says whose a role is. It gives no rights in a cluster, and in the GUI only what the role is a
[granter](#granters) of.
The name is shown next to the role, and "My roles" in the list of roles shows a person's own.
Click a person to see every role that they have access to, also through other roles: which way it
comes, and the last day of it. When there are several ways, it shows the one that lasts the longest.
A person can also be [imported](pome-notation.md) by their HSA-ID before they have logged in.
Only admins see People. Who got which role is also in the [audit](#audit), which everyone sees.

When a role is deleted in the GUI it is no longer theirs, so a new role with the same name
does not become theirs by itself.

## Granters

A granter decides who has a role, without having it and without being an admin. An admin chooses
the granters of a role on the role's page, among the roles that can log in. The granter is then
the [person](#people) that the chosen role belongs to, so it does nothing until it is someone's.
Being a granter has a last day too.

On the role's page a granter adds and removes members, and changes their last day. It is saved
right away, without a request. They also see the [requests](#requests) that ask for the role, and
decide those changes. The other changes in such a request wait for someone else.

| A granter cannot | Because |
| --- | --- |
| add a role of their own, or one that they are a member of, or approve a request for it | they would give themselves the access |
| add or remove a role that cannot log in, such as a team | its members would all get or lose the access |
| create roles, choose granters, or change anything else | that is for admins |

The rule is in [granters.py](../gui/server/granters.py), and the server checks it each time. It
only knows which roles are someone's if they are tied to them. So tie every role that a granter
uses to them, or they could add the other one.

It is not PostgreSQL's `ADMIN OPTION`, with which someone can always add themselves. PostgreSQL and
rolekeeper do not know who the granters are.

## Creating catalogs and schemas

"Can create catalogs, and schemas in them" is PostgreSQL's `CREATEDB`. The role owns the
catalogs it creates, so it can create schemas in them. To create schemas in a catalog that
is declared already, it needs that catalog's choice under Access instead.

`POME_CREATE_CATALOGS_FILE` names a file that says `yes` or `no`: whether this can be
chosen at all. It is read again for each call. With `no`, nobody can give it to a role, admins
included, and a request that asks for it can no longer be approved. A role that has it
keeps it until an admin takes it away. If the file cannot be read, it counts as `no`.

A role does not get `CREATEDB` from its parent roles, so it is set on the role that logs
in. rolekeeper's own role in the cluster must have it too, because PostgreSQL only lets a role
give what it has.

A catalog that someone creates this way is not declared, so rolekeeper leaves it alone: it has no
read and write roles, and is not among the choices under Access. If its owner is deleted in
the GUI, the role is [locked out](reconcile.md#orphaned-roles) and the catalog stays.

## How long access can last

`POME_LONGEST_ACCESS_DAYS` is how many days ahead access can end, at most: 730 unless it is set,
which is two years. It can be [in a file](setup.md#longest-access) instead, and then be changed without
a restart. It counts from the day when the access is given, so for a request that is when it is
approved. It is for everyone, admins and granters included, and for how long someone is a granter.

Access that is saved already keeps its end date if the limit is lowered, until someone changes that
date. A request that is waiting, and now asks for too long, must be altered. An import that has a later
date is refused. A restore uses the last day there can be instead, and says so.

## Requests

"Add to cart" puts the changes to a role in the cart instead of saving them. A cart can
hold changes to several roles. Only the person it belongs to sees it. The cart symbol next
to your name shows what is in it, and leads to the checkout. So does the button under the
access tree, when there is something in the cart. Submitting it there, with a title and a reason, makes it a request, which can no
longer be changed. People see their own requests, [granters](#granters) also the ones they can
decide something in, and admins everyone's.

The checkout can also be given a text in [Pome notation](pome-notation.md#requests). What it asks for
is put in the cart. So can Advanced under Roles, a button that opens
a box which starts with the role that is open.

A request can ask for a new role, which may be able to create catalogs, and for access and parent roles to be added or removed.
Everything it adds has a last day, at first one year ahead, or as far as [access can last](#how-long-access-can-last). It never makes a membership
shorter, and cannot ask for anything else, such as a comment or a role to be deleted.

An admin approves or rejects the whole request or the changes that are ticked, with a
note if they want. An admin may approve their own request. Approving saves the roles at
once, all of them or none. The changes are checked against what is declared at that
moment: if one no longer fits, for example because its role was deleted, nothing is saved,
the admin sees why, and the changes keep waiting.

A request has one of these statuses:

| Status | When |
| --- | --- |
| waiting for review | At least one change is not decided. "Partly decided" when some are. |
| approved | Every change was approved. |
| partly approved | Some changes were approved and the others rejected. Counted as approved. |
| rejected | Every change was rejected. |
| withdrawn | Whoever asked took it back. Found under All, and later under Archived. |
| archived | Its last decision was more than 7 days ago. Nothing is deleted. |

A change that cannot be approved as it is, is marked "must be altered" with the reason. For
example, its end date has passed, or the role already has the membership for at least as
long. In the cart, it has to be altered or taken out before the cart can be submitted. A
request that is submitted cannot be altered, so whoever asked moves it back to their cart, or it is
rejected. Requests are checked again each time they are shown.

Whoever asked can take back what is not decided yet, stale or not. "Move back to cart" puts the changes
in the cart, with the title and the reason, to be altered and submitted as a new request. Where the cart
already has a change of the same membership, that one stays. "Withdraw" only takes the request back.
Neither can be done while an approval is interrupted, because it may have been saved.

If rolekeeper's API does not answer while an approval is saved, it is not known whether the
roles were saved. The changes are then shown as interrupted, and can only be approved
again, which does no harm if they were saved.

A request can have changes in several clusters. Approving it first checks that the changes
fit in all of them, and saves nothing if one does not. Then it saves one cluster at a time,
because rolekeeper's API does. If saving fails in one of them, it stops there: what was saved
before it stays approved, and the rest waits again.

The carts and requests are in the GUI's own tables, not in rolekeeper's store, and rolekeeper's
API does not know of them. They are kept per platform, so several platforms can share
the tables. Each change keeps who decided it, when, and their note.

## Snapshots

Admins have a page of their own, Admin, where the roles of every cluster, or of one, can be
exported, imported and restored as text in [Pome notation](pome-notation.md). That page says
what is in the text, and what importing and restoring it does.

The app also takes a snapshot every hour, if something has changed since the latest. It keeps
them for 30 days and at most 168 of them, which [environment variables](setup.md#variables-of-the-gui)
change. The latest is never deleted. They are in the GUI's own tables, so download one to have
it somewhere else as well. Carts, requests and the audit are not in them.

An import or a restore first shows what would change. It then takes a snapshot of how things
are, so that it can be undone, and changes the declaration. The clusters get it at their next
reconcile, like any other change. A role that comes back has no password, and not what it was
granted on schemas.

One cluster is saved at a time, all of its roles or none, and what could not be saved is said.

## Platform

The name of the platform is shown next to the app's name. The GUI asks rolekeeper's API for it,
so it is only set there: see `platform_name` in the [config](../README.md#configuration),
and [how to change it](store.md#renaming-a-platform).

## Logging out

Whoever does nothing in the app for 30 minutes is logged out, and what they had not saved is
gone. `POME_IDLE_MINUTES` sets [how long](setup.md#variables-of-the-gui). Moving the mouse,
scrolling and typing count, in any tab that has the app open. A computer that slept for that long
is logged out when it wakes.

Both this and the button end the login in Keycloak, so it ends for the other apps that share it
too. Closing the page does not log anyone out, so the audit does not show it.

The browser keeps the time, not the server.

## Audit

Everything that people do in the GUI is recorded, and shown under Audit. Everyone who can
log in sees all of it, for every cluster, and can download it as a CSV file.

| Action | When |
| --- | --- |
| `user.first_sign_in` | Someone logged in for the first time. It has no `user.sign_in` as well. |
| `user.sign_in` | Someone logged in again. Once for each login, and not each time they open the page. |
| `user.sign_out` | Someone logged out, or was [logged out](#logging-out) after doing nothing. |
| `role.create`, `role.change`, `role.delete` | An admin saved or deleted a role without a request, or a granter added or removed a member. With each thing that became different. |
| `request.submit` | Someone submitted a request. With its changes and its reason. |
| `request.approve`, `request.reject` | An admin or a granter decided changes of a request. With their note. |
| `request.approval_failed` | They approved changes that could not be saved. With the reason. |
| `person.roles` | An admin changed which roles are a person's. |
| `role.granters` | An admin changed who the granters of a role are. |
| `snapshot.take`, `snapshot.download`, `snapshot.restore` | An admin took a snapshot, opened or downloaded one or an export, or restored one. |
| `roles.import` | An admin imported roles. With what became different for each. |
| `audit.download` | Someone downloaded the audit. With what they had chosen. |

An entry is written in the same transaction as what it is about, and nothing is saved in
rolekeeper if it cannot be written. An entry that is not confirmed is of a save that rolekeeper did
not answer, so it may or may not have been made.

Not recorded: what someone puts in their cart, because only they see it, attempts that are
refused, and what happens outside the GUI. That is calls straight to rolekeeper's API, and the
[reconciles](api.md#reconciles) that carry the roles to the cluster.

The entries are in the GUI's own tables, and the GUI never changes or removes one. Each has
its [class](../gui/server/audit.py), and the whole of it in the column `event`.

## Clusters and names

The roles of every cluster are in one list, which can be filtered to one cluster. Each role
belongs to one cluster, and a new role is created in the one that is chosen for it. The
cart and a [request](#requests) can hold changes in several clusters, and each change says
which one it is in.

A role has two names. The app shows the app name, and the cluster name when the mouse is over
it, under the heading of the role that is open, and while a new role gets its name. The
search finds both.

| Name | Example | What it is |
| --- | --- | --- |
| App name | `local_human_alice` | Without the platform and the environment, which are the same everywhere. When the list is filtered to one cluster, also without that: `human_alice`. |
| Cluster name | `slp_local_dev_human_alice` | The [name](roles.md#names) in PostgreSQL. At most 63 characters. |

## Keys

The bar at the bottom shows what each key does on the page that is open. A click on it
does the same.

| Key | What it does |
| --- | --- |
| `←` `→` | The previous or next tab. |
| `↑` `↓` | The previous or next role in the list. |
| `/` | Search the roles. `Esc` leaves the field. |
| `m` | Maximize or minimize the access tree of the role. `Esc` minimizes it. |
| `c` | Create a role. |
| `a` | Open or close Advanced under Roles, where a [request](pome-notation.md#requests) is written in Pome notation. `Esc` closes it too. |
| `p` | What [Pome notation](pome-notation.md) looks like. |
| `u` | Act as the next user. Only with the dev login. |
| `t` | Switch between the light and the dark theme. |

## Settings

The variables and the secret files are in [setup](setup.md), with their formats.

## Working locally

With rolekeeper's API running on port 8000 and the `PG*` variables set, from the root of the repository:

```sh
uv pip install --system --native-tls -r gui/requirements.txt
POME_DEV_LOGIN=true uvicorn gui.server.app:app --port 8100 --reload
```

and in `gui/web`, for the page at http://127.0.0.1:5174:

```sh
npm install
npm run dev
```

`npm run check` checks the types. `npm run types` generates `src/lib/schema.ts` from
the Python classes; run it when a class that the GUI's server returns has changed.

The store must hold a cluster. This stores the one in [example.py](../example.py),
with the connection that the `PG*` variables name, and replaces what is declared for a cluster
called `local`, here the one on port 5432:

```sh
python -c '
from example import CLUSTER, CONFIG, example_declaration
from api.cluster import Cluster
from api.storing.store import Store
with Store.connect(config=CONFIG) as store:
    store.create_tables()
    store.track_clusters(
        clusters=[Cluster.at(name=CLUSTER, host="localhost", port=5432)]
    )
    store.save_cluster_declaration(cluster_declaration=example_declaration(connection=store.connection))
'
```

## Tests in a browser

They do tasks in the app as a person would, then reconcile, and look in PostgreSQL for what came
of it: which roles there are, and what they can read and write. They are in
[tests/browser/](../tests/browser).

They start a PostgreSQL in Docker, rolekeeper and the GUI for themselves, and take them away
afterwards. Nothing that runs already is used. They need Docker, the web app built with
`npm run build`, and once the browser:

```sh
uvx playwright@1.58.0 install chromium
```

Then, from the top folder:

```sh
uv run --no-project --python 3.12 --native-tls \
  --index-url https://artifactory.kim.karolinska.se/artifactory/api/pypi/pypi/simple \
  --with-requirements gui/requirements.txt --with-requirements tests/browser/requirements.txt \
  python -m pytest tests/browser
```

To watch them, add `--headed --slowmo 1800`. A box at the bottom right then says what is done, and
what is found in PostgreSQL. For only one of them, add `-k` and a part of its name, such as
`-k granter`. `python -m pytest` without a folder leaves them out.

## Training videos

Each video is a script in [clips/](../clips) that does a task in the app, with captions and a mouse
pointer. When the app has changed, record it again instead of editing the video. The videos are saved
in `clips/out/`, which is not in git.

It needs the same as the [tests in a browser](#tests-in-a-browser), and ffmpeg. From the top folder:

```sh
uv run --no-project --python 3.12 --native-tls \
  --index-url https://artifactory.kim.karolinska.se/artifactory/api/pypi/pypi/simple \
  --with-requirements gui/requirements.txt --with-requirements tests/browser/requirements.txt \
  python -m clips.pome_notation
```

| Script | What it shows |
| --- | --- |
| `clips.ask_for_access` | How to ask for access with the form. |
| `clips.pome_notation` | Every option of [Pome notation](pome-notation.md), in an import and in a request. |

A new one is a script like these, with `recorded` from [recorder.py](../clips/recorder.py). Write Pome
notation with the long flags in it, such as `--parent` and not `-p`, so that it is easy to understand.

## Image

```sh
docker build --platform linux/amd64 -f gui/Dockerfile -t rolekeeper-gui .
```

Mount the file with the admins where `POME_ADMINS_FILE` says. It listens on port 8100, and answers `/healthz` without a login.
