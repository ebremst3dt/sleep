# Setup

Everything that has to be set to run the app: the environment variables, the secret files
and the format of each.

The app is two programs, with one PostgreSQL catalog for what they store:

| Program | What it is | Reached by |
| --- | --- | --- |
| [API](api.md) | Keeps what is declared, and carries it to the clusters. It has no login. | Only the GUI. Never expose it. |
| [GUI](gui.md) | PomeGrant: the web page, and the login in front of the API. | People, on port 8100. |

## Secret files

Each file is named by an environment variable that holds its path. They are plain text in
UTF-8. Spaces and line breaks around a value do not matter. A changed file is
read without a restart.

| File | Variable | Program | Required |
| --- | --- | --- | --- |
| [Clusters](#clusters) | `RK_CLUSTERS_FILE` | API | To manage clusters by name and URI |
| [Admins](#admins) | `POME_ADMINS_FILE` | GUI | Yes, with Keycloak |
| [Platform name](#platform-name-and-short-name) | `RK_PLATFORM_NAME_FILE` | API | No |
| [Platform short name](#platform-name-and-short-name) | `RK_PLATFORM_SHORT_NAME_FILE` | API and GUI, the same | No |
| [Create catalogs](#create-catalogs) | `POME_CREATE_CATALOGS_FILE` | GUI | No |
| [Longest access](#longest-access) | `POME_LONGEST_ACCESS_DAYS_FILE` | GUI | No |
| [Passwords](#passwords) | `PGPASSFILE` | API and GUI | No, `PGPASSWORD` works too |

### Clusters

One cluster per line: its name, an equals sign and its URI. Either form of URI works.

```text
# A line that starts with # is a comment.
main = postgresql://rolekeeper:secret@db.example.com:5432
reports = host=reports.example.com port=5432 user=rolekeeper password=secret
```

- **Name**: at most 16 lowercase letters and digits, starting with a letter. It becomes part of every
  role name in the cluster, so choose one to keep.
- **URI**: must have one host. Without a port it is 5432. In the first form, special characters
  in the password are percent-encoded: `@` is `%40`, `/` is `%2F`, `#` is `%23`, `%` is `%25`.
- A `#` after a URI is not a comment.

A new line is picked up within a minute, and its cluster is reconciled at once, unless its timer
[starts off](#4-look-at-the-plan-of-a-new-cluster). If any line is wrong, no cluster is reconciled until it is
corrected; the log says which line. More about [this file](store.md#the-clusters-file).

### Admins

One HSA-ID per line, or several with commas between them. Upper and lower case are the same,
and what follows a `#` is a comment.

```text
SE2321000016-AB12  # Ada
SE2321000016-CD34, SE2321000016-EF56
```

If the file cannot be read, nobody is an admin.

### Platform name and short name

Each file holds only the name.

| | Example | Format |
| --- | --- | --- |
| Name | `Dataplattform` | Any text. Shown in the GUI. |
| Short name | `dpl` | At most 8 lowercase letters and digits, starting with a letter. Starts every role name. |

Keep the short name and the cluster names as short as you can: PostgreSQL allows 63 characters
for a whole role name, and they take the first part of each one.

Decide both before the first role is created. Changing them later takes
[more than a new value](store.md#renaming-a-platform).

### Create catalogs

`yes` or `no` (`true` and `false` work too): whether the GUI can let a role
[create catalogs](gui.md#creating-catalogs-and-schemas). Without the setting it is `yes`. If the file
cannot be read, or says something else, it is `no`.

### Longest access

A number from `1` to `3650`: how many days ahead [access can end](gui.md#how-long-access-can-last), at
most. If the file cannot be read, or says something else, the GUI does not start. When that happens
while it runs, it keeps to what the file said at the start, and the log says so.

### Passwords

libpq's [password file](https://www.postgresql.org/docs/18/libpq-pgpass.html), for the
connections below that do not get their password from a URI. One connection per line:

```text
host:port:catalog:user:password
store.example.com:5432:rolekeeper:rolekeeper_api:secret
```

A `:` or `\` in the password has a `\` in front of it. The file must not be readable by
anyone else (`chmod 600`), or libpq ignores it.

## Variables of the API

`true` and `false` can be in upper or lower case. Anything else, such as `1` or `yes`, stops the
program from starting. A variable that is empty counts as not set, here and for the GUI.

| Variable | Default | Format |
| --- | --- | --- |
| `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER` | libpq's | Where the API's own tables are. Use a catalog that the app does not manage. |
| `PGPASSWORD`, or `PGPASSFILE` | | The password, or the [file](#passwords) with it. |
| `PGSSLMODE` | `prefer` | Such as `verify-full`. Also used for a cluster whose URI does not say. |
| `RK_CLUSTERS_FILE` | none | Path to the [clusters](#clusters). |
| `RK_PLATFORM_NAME`, or `RK_PLATFORM_NAME_FILE` | `rolekeeper` | The name, or the path to it. Not both. |
| `RK_PLATFORM_SHORT_NAME`, or `RK_PLATFORM_SHORT_NAME_FILE` | `slp` | The short name, or the path to it. Not both. |
| `RK_ENVIRONMENT_SLUG` | `dev_` | Such as `prod_`, with the underscore. Part of every role name. |
| `RK_HUMAN_SLUG` | `human_` | With the underscore. Starts a person's name. |
| `RK_SERVICE_ACCOUNT_SLUG` | `serviceacc_` | With the underscore. Starts a program's name. |
| `RK_RECONCILE_MINUTES` | `10` | `5` to `1440`, or `0` for off. How often a new cluster is reconciled. |
| `RK_CREATE_SCHEMAS` | `false` | `true` or `false`: whether a declared schema that is missing is created. |
| `RK_ALLOW_PUBLIC` | `true` | `true` or `false`: whether anything may be [granted to PUBLIC](public-schemas.md). |
| `RK_COMPARE_ROLE_COMMENTS` | `false` | `true` or `false`: whether a changed comment reaches a role that exists. |
| `RK_COMPARE_ROLE_SETTINGS` | `false` | `true` or `false`: the same for a role's settings. |
| `RK_STORE_SCHEMA` | `zzz_store` | The schema of the API's own tables. |
| `RK_POSTGRES_VERSION` | `18` | Only `18` is supported. |
| `RK_DEBUG`, `RK_DEBUG_READ`, `RK_DEBUG_PLAN`, `RK_DEBUG_APPLY` | `false` | `true` or `false`: more [logging](logging.md), in all or one of the steps. |

## Variables of the GUI

Either `POME_OIDC_ISSUER` or `POME_DEV_LOGIN` must be set, and not both. Otherwise the GUI
does not start.

| Variable | Default | Format |
| --- | --- | --- |
| `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD` or `PGPASSFILE`, `PGSSLMODE` | libpq's | Where the GUI's own tables are: people, carts, requests, snapshots and the audit. It can be the same catalog as the API's. |
| `RK_PLATFORM_SHORT_NAME`, or `RK_PLATFORM_SHORT_NAME_FILE` | `slp` | **The same as for the API.** |
| `RK_ENVIRONMENT_SLUG`, `RK_HUMAN_SLUG`, `RK_SERVICE_ACCOUNT_SLUG` | as for the API | **The same as for the API.** |
| `POME_ROLEKEEPER_URL` | `http://127.0.0.1:8000` | The address of the API. |
| `POME_OIDC_ISSUER` | | The Keycloak realm, such as `https://sso.example.org/realms/main`. |
| `POME_OIDC_CLIENT_ID` | | The [client](#keycloak) in that realm. Required with an issuer. |
| `POME_ADMINS_FILE` | | Path to the [admins](#admins). Required with an issuer. |
| `POME_OIDC_AUDIENCE` | the client id | The audience that a token must have. |
| `POME_OIDC_ID_CLAIM` | `preferred_username` | The claim of the token that holds the HSA-ID. |
| `POME_OIDC_READER_ROLE` | none | The Keycloak role that is needed to use the app. Unset, everyone who can log in to the realm may see the roles and ask for changes. |
| `POME_OIDC_JWKS_URL` | from the issuer | Where the GUI's server gets the signing keys, when it cannot reach the issuer at the address the browser uses. |
| `POME_IDLE_MINUTES` | `30` | `1` to `1440`. Whoever does nothing in the app for this many minutes is [logged out](gui.md#logging-out). |
| `POME_LONGEST_ACCESS_DAYS`, or `POME_LONGEST_ACCESS_DAYS_FILE` | `730` | `1` to `3650`, or the path to a [file](#longest-access) with it. Not both. How many days ahead [access can end](gui.md#how-long-access-can-last), at most. |
| `POME_CREATE_CATALOGS_FILE` | none | Path to the file that says whether roles may [create catalogs](#create-catalogs). Unset, they may. |
| `POME_SNAPSHOT_HOURS` | `1` | `1` to `168`. How often a [snapshot](gui.md#snapshots) is taken, if something has changed. |
| `POME_SNAPSHOT_DAYS` | `30` | `1` to `3650`. How many days a snapshot is kept. The latest is always kept. |
| `POME_SNAPSHOT_MOST` | `168` | `1` to `10000`. How many snapshots are kept. |
| `POME_TIME_ZONE` | `Europe/Stockholm` | Where a day starts and ends in [Pome notation](pome-notation.md), such as `UTC`. |
| `POME_SCHEMA` | `zzz_gui` | The schema of the GUI's own tables. |
| `POME_STATIC_DIR` | `gui/web/dist`, set in the image | The built web page. |
| `POME_DEV_LOGIN` | `false` | `true` replaces the login with made-up users. Only for [working locally](gui.md#working-locally): **anyone who reaches the page is then an admin.** |

## What can be changed without a restart

A running program does not see a changed environment variable. It only sees what has changed in a
file that a variable names. Everything else takes a restart, which is a few seconds and logs nobody out.

| Variable | Without a restart | Good to know |
| --- | --- | --- |
| `RK_CLUSTERS_FILE` | Yes, within a minute | |
| `POME_ADMINS_FILE` | Yes, at once | |
| `POME_CREATE_CATALOGS_FILE` | Yes, at once | |
| `POME_LONGEST_ACCESS_DAYS_FILE` | Yes, at once | An open page suggests dates by the old limit until it is reloaded. |
| `PGPASSFILE` | Yes, at the next connection | Use it instead of `PGPASSWORD`, which takes a restart. |
| `RK_PLATFORM_NAME_FILE` | Yes, but do not | The stored clusters belong to the old name, so the app no longer shows them. See [renaming a platform](store.md#renaming-a-platform). |
| `RK_PLATFORM_SHORT_NAME_FILE` | Yes, but do not | It is part of every role name, so the roles that exist no longer match. |
| `RK_ENVIRONMENT_SLUG`, `RK_HUMAN_SLUG`, `RK_SERVICE_ACCOUNT_SLUG` | No | The same: choose them once. |
| `RK_STORE_SCHEMA`, `POME_SCHEMA` | No | It is where the data is. With another name the app starts empty. |
| `RK_RECONCILE_MINUTES` | No | Only for new clusters. Each cluster has its own, which the [API](api.md) changes at once. |
| `RK_CREATE_SCHEMAS`, `RK_ALLOW_PUBLIC`, `RK_COMPARE_ROLE_COMMENTS`, `RK_COMPARE_ROLE_SETTINGS` | No | Changes what the next reconcile does. |
| `RK_DEBUG`, `RK_DEBUG_READ`, `RK_DEBUG_PLAN`, `RK_DEBUG_APPLY` | No | |
| `RK_POSTGRES_VERSION` | No | |
| `POME_TIME_ZONE` | No | A day in an older snapshot then ends at another time. |
| `POME_IDLE_MINUTES`, `POME_SNAPSHOT_HOURS`, `POME_SNAPSHOT_DAYS`, `POME_SNAPSHOT_MOST` | No | |
| `POME_OIDC_ISSUER`, `POME_OIDC_CLIENT_ID`, `POME_OIDC_AUDIENCE`, `POME_OIDC_ID_CLAIM`, `POME_OIDC_JWKS_URL` | No | |
| `POME_OIDC_READER_ROLE` | No | Who has the role is changed in Keycloak. |
| `POME_DEV_LOGIN` | No | Never in production. |
| `POME_ROLEKEEPER_URL`, `POME_STATIC_DIR` | No | |
| `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGSSLMODE` | No | |

## Setting it up

### 1. Accounts in PostgreSQL

Where the app keeps its own tables, as a superuser:

```sql
CREATE ROLE rolekeeper_api LOGIN PASSWORD 'secret';
CREATE ROLE pomegrant LOGIN PASSWORD 'secret';
CREATE DATABASE rolekeeper;
GRANT CREATE ON DATABASE rolekeeper TO rolekeeper_api, pomegrant;
```

In each cluster that it manages, the account of the URI:

```sql
CREATE ROLE rolekeeper LOGIN CREATEROLE CREATEDB PASSWORD 'secret';
```

`CREATEDB` is only needed when roles may create catalogs. For each catalog that is declared, the
account must also be able to pass on access to it:
`GRANT CREATE ON DATABASE warehouse TO rolekeeper WITH GRANT OPTION`.

### 2. The API

There is no image for it yet. From the root of the repository, with its variables set.
The packages come from the Artifactory that `gui/requirements.txt` names, and `--native-tls`
makes uv trust the certificates that the computer does.

```sh
uv pip install --system --native-tls -r gui/requirements.txt

# Once, and again after an upgrade: creates the API's tables.
python -c '
from config import Config
from store.store import Store
with Store.connect(config=Config()) as store:
    store.create_tables()
'

uvicorn api.app:app --port 8000
```

It then only answers on the same machine. With `--host 0.0.0.0` the GUI can reach it from another
one, and then the network has to keep everyone else out.

Run one copy of it: each copy has the timers that reconcile the clusters. It is working when
`GET /platform` lists the clusters of the file.

### 3. The GUI

```sh
docker build --platform linux/amd64 -f gui/Dockerfile -t rolekeeper-gui .
docker run -p 8100:8100 --env-file gui.env -v "$PWD/secrets:/secrets:ro" rolekeeper-gui
```

With a `gui.env` such as this one. The values have no quotes around them.

```text
PGHOST=store.example.com
PGDATABASE=rolekeeper
PGUSER=pomegrant
PGPASSWORD=secret
RK_PLATFORM_SHORT_NAME_FILE=/secrets/platform-short-name
RK_ENVIRONMENT_SLUG=prod_
POME_ROLEKEEPER_URL=http://rolekeeper-api:8000
POME_OIDC_ISSUER=https://sso.example.org/realms/main
POME_OIDC_CLIENT_ID=pomegrant
POME_ADMINS_FILE=/secrets/admins
POME_CREATE_CATALOGS_FILE=/secrets/create-catalogs
```

It creates its own tables when it starts, and runs as user 2401, who must be able to read the
secret files. `GET /healthz` answers without a login.

#### Keycloak

The app sends people to Keycloak to log in, and Keycloak decides how. To log in with a SITHS
card, the realm must offer that already; nothing is set for it here.

A public client with the standard flow and PKCE. The GUI's address is its valid redirect URI,
its valid post logout redirect URI and its web origin. The token must have the client in its
audience (`aud`), which in Keycloak takes an audience mapper, and the HSA-ID in the claim that
`POME_OIDC_ID_CLAIM` names. That is `preferred_username` unless it is set; a realm with SITHS can have
it in another one, such as `employeeHsaId`. With the wrong claim nobody is an admin.

### 4. Look at the plan of a new cluster

A new cluster is reconciled within a minute, and its first reconcile drops every role that starts
with the [prefix](roles.md#names) of the cluster and is not declared. To look first, set
`RK_RECONCILE_MINUTES` to `0` before the cluster is added to the file, so that it starts with its
timer off. Look at the plan, then turn the timer on:

```sh
curl 'http://127.0.0.1:8000/clusters/main/plan'
curl -X PUT 'http://127.0.0.1:8000/clusters/main/reconcile-interval?minutes=10'
```

## What the app does not do yet

- **Passwords.** The GUI creates roles that can log in, but cannot set a password for them.
  Set it in the cluster, with `\password` in psql.
- **Catalogs and schemas.** Those that readers and writers get access to are declared
  [in Python](store.md). Until then the GUI has nothing to choose under Access.
