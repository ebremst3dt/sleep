from __future__ import annotations
from collections.abc import Sequence
from dataclasses import dataclass
from typing import LiteralString
import psycopg
from psycopg import sql

# The app's own state: what is declared for each cluster it manages. {schema} is the
# config's store_schema, and a doubled brace is a single one in the SQL.
CREATE_TABLES: LiteralString = """
CREATE SCHEMA IF NOT EXISTS {schema};

-- One managed cluster of a platform, and where it is reached: the host, or the directory of its
-- socket, and the port. The user and password are not stored.
CREATE TABLE IF NOT EXISTS {schema}.cluster (
    name text PRIMARY KEY,
    -- The platform the cluster is part of: the config's platform_name of the app
    -- that manages it.
    platform text NOT NULL,
    host text NOT NULL,
    port integer NOT NULL,
    -- Whether a pulse applies the plan it makes for the cluster. When false the plan
    -- is only recorded, so that someone can look at it first.
    apply_changes boolean NOT NULL DEFAULT false,
    -- How many minutes pass between two pulses of the cluster. NULL = the timer is
    -- off for it.
    pulse_minutes integer CHECK (pulse_minutes BETWEEN 5 AND 1440)
);

-- postgres.role.Role, one row per declared role.
CREATE TABLE IF NOT EXISTS {schema}.role (
    cluster text NOT NULL REFERENCES {schema}.cluster ON DELETE CASCADE,
    name text NOT NULL,
    superuser boolean NOT NULL DEFAULT false,
    inherit boolean NOT NULL DEFAULT true,
    create_role boolean NOT NULL DEFAULT false,
    create_catalog boolean NOT NULL DEFAULT false,
    login boolean NOT NULL DEFAULT false,
    replication boolean NOT NULL DEFAULT false,
    bypass_rls boolean NOT NULL DEFAULT false,
    -- NULL = no limit.
    connection_limit integer CHECK (connection_limit >= 0),
    -- A SCRAM-SHA-256 hash, never plain text.
    hashed_password text CHECK (hashed_password LIKE 'SCRAM-SHA-256$%'),
    valid_until timestamptz,
    -- ALTER ROLE ... SET: setting name to its value, or to a list of values.
    settings jsonb NOT NULL DEFAULT '{{}}',
    comment text,
    PRIMARY KEY (cluster, name)
);

-- Role.member_of: member gets everything parent has.
CREATE TABLE IF NOT EXISTS {schema}.membership (
    cluster text NOT NULL,
    member text NOT NULL,
    parent text NOT NULL,
    PRIMARY KEY (cluster, member, parent),
    FOREIGN KEY (cluster, member) REFERENCES {schema}.role ON DELETE CASCADE,
    FOREIGN KEY (cluster, parent) REFERENCES {schema}.role ON DELETE CASCADE
);
-- Role.member_until. NULL = it has no end date. Added later than the table.
ALTER TABLE {schema}.membership ADD COLUMN IF NOT EXISTS valid_until timestamptz;

-- ClusterDeclaration.membership_admins: admin may decide who is a member of role.
CREATE TABLE IF NOT EXISTS {schema}.membership_admin (
    cluster text NOT NULL,
    role text NOT NULL,
    admin text NOT NULL,
    PRIMARY KEY (cluster, role, admin),
    FOREIGN KEY (cluster, role) REFERENCES {schema}.role ON DELETE CASCADE,
    FOREIGN KEY (cluster, admin) REFERENCES {schema}.role ON DELETE CASCADE
);

-- postgres.catalog.Catalog: a catalog of the managed cluster that has declared
-- grants or schemas. Only its name is stored: the app does not create catalogs.
CREATE TABLE IF NOT EXISTS {schema}.catalog (
    cluster text NOT NULL REFERENCES {schema}.cluster ON DELETE CASCADE,
    name text NOT NULL,
    PRIMARY KEY (cluster, name)
);

-- postgres.schema.Schema, without its grants.
CREATE TABLE IF NOT EXISTS {schema}.schema (
    cluster text NOT NULL,
    catalog text NOT NULL,
    name text NOT NULL,
    owner text,
    comment text,
    PRIMARY KEY (cluster, catalog, name),
    FOREIGN KEY (cluster, catalog) REFERENCES {schema}.catalog ON DELETE CASCADE,
    FOREIGN KEY (cluster, owner) REFERENCES {schema}.role ON DELETE CASCADE
);

-- Schema.table_creators: a role besides the owner that creates tables in the schema.
CREATE TABLE IF NOT EXISTS {schema}.table_creator (
    cluster text NOT NULL,
    catalog text NOT NULL,
    schema text NOT NULL,
    role text NOT NULL,
    PRIMARY KEY (cluster, catalog, schema, role),
    FOREIGN KEY (cluster, catalog, schema) REFERENCES {schema}.schema ON DELETE CASCADE,
    FOREIGN KEY (cluster, role) REFERENCES {schema}.role ON DELETE CASCADE
);

-- CatalogGrant, SchemaGrant, TableGrant and SequenceGrant: privileges for one
-- grantee on a catalog, on a schema, or on all tables or all sequences of a schema.
CREATE TABLE IF NOT EXISTS {schema}.privilege_grant (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cluster text NOT NULL,
    catalog text NOT NULL,
    -- NULL = the grant is on the catalog itself.
    schema text,
    -- reconciling.change.TargetKind
    target text NOT NULL CHECK (target IN ('catalog', 'schema', 'tables', 'sequences')),
    -- NULL = PUBLIC.
    grantee text,
    -- The keywords between GRANT and ON, such as {{SELECT,INSERT}}.
    privileges text[] NOT NULL CHECK (cardinality(privileges) > 0),
    -- WITH GRANT OPTION: only for a grant on a schema.
    with_grant_option boolean NOT NULL DEFAULT false,
    CHECK ((target = 'catalog') = (schema IS NULL)),
    CHECK (target = 'schema' OR NOT with_grant_option),
    FOREIGN KEY (cluster, catalog) REFERENCES {schema}.catalog ON DELETE CASCADE,
    FOREIGN KEY (cluster, catalog, schema) REFERENCES {schema}.schema ON DELETE CASCADE,
    FOREIGN KEY (cluster, grantee) REFERENCES {schema}.role ON DELETE CASCADE
);

-- One time the app reconciled a cluster: every catalog that is declared for it.
CREATE TABLE IF NOT EXISTS {schema}.pulse (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cluster text NOT NULL REFERENCES {schema}.cluster ON DELETE CASCADE,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- NULL = it is still running, or the app stopped in the middle of it.
    finished_at timestamptz
);

-- One reconcile of one catalog of the pulse's cluster.
CREATE TABLE IF NOT EXISTS {schema}.run (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    pulse bigint NOT NULL REFERENCES {schema}.pulse ON DELETE CASCADE,
    catalog text NOT NULL,
    started_at timestamptz NOT NULL,
    finished_at timestamptz NOT NULL,
    -- store.runs.RunOutcome
    outcome text NOT NULL CHECK (outcome IN ('applied', 'previewed', 'failed')),
    -- Why it failed. NULL = it did not.
    error text,
    -- reconciling.planning.summary.PlanSummary as JSON. NULL = it failed before
    -- there was a plan.
    plan jsonb,
    CHECK ((outcome = 'failed') = (error IS NOT NULL))
);
"""


@dataclass(frozen=True)
class StoreTables:
    """No PostgreSQL equivalent: runs queries on the store's tables."""

    connection: psycopg.Connection
    schema: str  # the schema that the tables are in: the config's store_schema

    def execute(
        self, query: LiteralString, parameters: Sequence[object] | None = None
    ) -> psycopg.Cursor:
        """With {schema} in the query replaced by the schema of the tables."""
        return self.connection.execute(
            sql.SQL(query).format(schema=sql.Identifier(self.schema)), parameters
        )
