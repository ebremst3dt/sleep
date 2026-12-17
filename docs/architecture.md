# Architecture

From the page in the browser to the clusters.

```mermaid
flowchart TD
    person(["Person"]) --> web

    subgraph pomegrant ["PomeGrant"]
        web["Frontend<br/>Svelte, gui/web"]
        server["Backend<br/>FastAPI, gui/server<br/>checks the login and who may do what"]
        web -- "/api, with the token" --> server
    end

    web -- "logs in" --> keycloak["Keycloak"]
    server -. "signing keys" .-> keycloak
    admins[/"Admins file"/] --> server

    subgraph rolekeeper ["rolekeeper"]
        api["API<br/>FastAPI, api/<br/>has no login"]
        timer["Timer<br/>one for each cluster"]
        reconcile["Reconcile<br/>roles, then each catalog, then cleanup"]
        api -- "run now" --> reconcile
        timer --> reconcile
    end

    server -- "declared roles" --> api
    clusters[/"Clusters file<br/>names and URIs"/] --> reconcile

    subgraph postgres ["PostgreSQL for the app's own tables"]
        gui_tables[("zzz_gui<br/>people, granters, carts, requests,<br/>snapshots, audit")]
        store[("zzz_store<br/>what is declared, settings,<br/>history of reconciles")]
    end

    server --> gui_tables
    api --> store
    reconcile -- "what should be there" --> store

    subgraph managed ["The managed PostgreSQL clusters"]
        one[("Cluster main")]
        two[("Cluster reports")]
    end

    reconcile -- "reads what is there,<br/>changes what differs" --> one
    reconcile --> two
```

- The GUI never connects to a managed cluster. Saving a role only changes what is declared; the next
  [reconcile](reconcile.md) carries it out.
- What is in a cluster is read each time, and is not stored. A change that someone makes directly in
  it is found at the next reconcile.
- A new cluster is changed at its first reconcile. [Look at its plan first](setup.md#4-look-at-the-plan-of-a-new-cluster).
- The API has no login, so only the backend may be able to reach it.
- The API's code is in [api/](../api/) and the backend's in [gui/server/](../gui/server/). Neither imports the
  other. What both use, such as `Role` and how roles are named, is in [shared/](../shared/).

## What configures each program

Each box is a group of environment variables. **Bold** ones have no default that works in production.
The formats and defaults are in [setup](setup.md#variables-of-the-api).

```mermaid
flowchart LR
    subgraph for_rolekeeper ["Only rolekeeper"]
        r_store["<b>Its own tables</b><br/><b>PGHOST, PGDATABASE, PGUSER</b><br/><b>PGPASSWORD or PGPASSFILE</b><br/>PGPORT, PGSSLMODE<br/>RK_STORE_SCHEMA"]
        r_clusters["<b>What it manages</b><br/><b>RK_CLUSTERS_FILE</b><br/>RK_PLATFORM_NAME, or _FILE<br/>RK_POSTGRES_VERSION"]
        r_reconcile["<b>How it reconciles</b><br/>RK_RECONCILE_MINUTES<br/>RK_ALLOW_PUBLIC<br/>RK_COMPARE_ROLE_COMMENTS<br/>RK_COMPARE_ROLE_SETTINGS"]
        r_log["<b>Logging</b><br/>RK_DEBUG<br/>RK_DEBUG_READ, _PLAN, _APPLY"]
    end

    subgraph for_both ["The same in both"]
        names["<b>What role names are made of</b><br/>RK_PLATFORM_SHORT_NAME, or _FILE<br/>RK_ENVIRONMENT_SLUG<br/>RK_HUMAN_SLUG<br/>RK_SERVICE_ACCOUNT_SLUG"]
    end

    subgraph for_pomegrant ["Only PomeGrant"]
        g_store["<b>Its own tables</b><br/><b>PGHOST, PGDATABASE, PGUSER</b><br/><b>PGPASSWORD or PGPASSFILE</b><br/>PGPORT, PGSSLMODE<br/>POME_SCHEMA"]
        g_api["<b>Where rolekeeper is</b><br/><b>POME_ROLEKEEPER_URL</b>"]
        g_login["<b>Logging in</b><br/><b>POME_OIDC_ISSUER</b><br/><b>POME_OIDC_CLIENT_ID</b><br/><b>POME_ADMINS_FILE</b><br/>POME_OIDC_AUDIENCE<br/>POME_OIDC_ID_CLAIM<br/>POME_OIDC_READER_ROLE<br/>POME_OIDC_JWKS_URL<br/>POME_IDLE_MINUTES<br/>POME_DEV_LOGIN, only locally"]
        g_app["<b>What the app does</b><br/>POME_LONGEST_ACCESS_DAYS, or _FILE<br/>POME_CREATE_CATALOGS_FILE<br/>POME_SNAPSHOT_HOURS<br/>POME_SNAPSHOT_DAYS<br/>POME_SNAPSHOT_MOST<br/>POME_TIME_ZONE<br/>POME_STATIC_DIR"]
    end

    for_rolekeeper --> rolekeeper(["rolekeeper"])
    names --> rolekeeper
    names --> pomegrant(["PomeGrant"])
    for_pomegrant --> pomegrant

    classDef settings text-align:left
    class r_store,r_clusters,r_reconcile,r_log,names,g_store,g_api,g_login,g_app settings
```

`PGHOST` and the others that start with `PG` have the same names in both, but each program has its
own values.

## From a request to access

```mermaid
sequenceDiagram
    actor user as User
    actor admin as Admin or granter
    participant gui as PomeGrant
    participant api as rolekeeper
    participant cluster as Cluster

    user->>gui: Submits a request: join analyst until 30 June
    gui->>gui: Saves the request
    admin->>gui: Approves
    gui->>api: Saves the role with the new membership
    api->>api: Stores what is declared
    Note over api: Next reconcile
    api->>cluster: Reads roles and privileges
    api->>cluster: GRANT analyst TO alice
    Note over api: First reconcile after 30 June
    api->>cluster: REVOKE analyst FROM alice
```

More about each part: the [GUI](gui.md), the [API](api.md), the [store](store.md) and
[what has to be set](setup.md).
