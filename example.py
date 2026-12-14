"""Run without arguments to print the roles and the grant statements for the example
cluster, or with
role names to print what each of those roles has access to, or with the word plan
to print what reconciling the roles with the server would do, or with the word demo
to print a plan against a made-up cluster that has drifted, so that every kind of
change shows up, removals too:

    python3 example.py zzz_dev_human_alice zzz_dev_human_bob
    python3 example.py plan
    python3 example.py demo

Those change nothing: the connection is only used to hash the password and, for
plan, to read. Two more do change the cluster, to give plan something to remove:

    python3 example.py drift    creates a few roles and grants that are not declared
    python3 example.py clean    takes away what drift created

Connection settings come from the usual PG* environment variables. drift and clean
need a role that may create roles, and plan needs PGDATABASE to be the catalog the
example declares.

The catalog is assumed to exist. Its schemas are created by the pipeline service
account, so everything comes in the order it has to run: roles, the grant on the
catalog, then, once the pipeline has created the schemas, the grants on those. With
ZZZ_CREATE_SCHEMAS=True the plan creates the missing schemas itself, owned by the
pipeline account.
"""

from dataclasses import replace
from datetime import datetime
import sys
import psycopg
from psycopg import sql
from config import Config
from logs import Colour, coloured, setup_logging, timestamp
from postgres.catalog import Catalog, CatalogGrant, CatalogPrivilege
from postgres.cluster import Cluster
from postgres.grants import TableGrant, TablePrivilege
from postgres.password import hash_password
from postgres.role import Role, RoleName
from postgres.schema import SchemaGrant, SchemaPrivilege
from reconcile.change import DropRole
from reconcile.planning.plan import Plan
from reconcile.reading.read import read_cluster_state
from reconcile.state import ClusterState, DefaultPrivilegesKey, RelationName
from role_names import RoleNames, RoleType
from schema_roles import (
    catalog_create_grant,
    catalog_create_role,
    read_write_schema,
    schema_roles,
)
from visualization.access import access_tree, highest_role_type

CATALOG = "warehouse"
SCHEMAS = ("raw", "marts", "finance")

# Unless the ZZZ_ environment variables say otherwise, every role starts with
# zzz_dev_, and a role that can log in continues with human_ or serviceacc_.
CONFIG = Config()
NAMES = RoleNames(CONFIG)

EMPLOYEE = NAMES.group("employee")
ANALYST = NAMES.group("analyst")
SENIOR_ANALYST = NAMES.group("senior_analyst")
ENGINEER = NAMES.group("engineer")
# Service account that creates the schemas and their tables.
PIPELINE = NAMES.service_account("pipeline")
CREATE = NAMES.catalog_create(CATALOG)


def read(schema: str) -> RoleName:
    return NAMES.schema(CATALOG, schema, RoleType.READ)


def write(schema: str) -> RoleName:
    return NAMES.schema(CATALOG, schema, RoleType.WRITE)


def example_cluster(connection: psycopg.Connection) -> Cluster:
    return Cluster(
        config=CONFIG,
        connection=connection,
        roles=(
            *(
                role
                for schema in SCHEMAS
                for role in schema_roles(NAMES, CATALOG, schema)
            ),
            # Three levels: senior_analyst is an analyst, an analyst is an employee.
            Role(EMPLOYEE, member_of=(read("marts"),)),
            Role(ANALYST, member_of=(EMPLOYEE, read("finance"))),
            Role(SENIOR_ANALYST, member_of=(ANALYST, write("finance"))),
            Role(ENGINEER, member_of=(EMPLOYEE, read("raw"), write("marts"))),
            Role(
                NAMES.human("alice"),
                login=True,
                member_of=(SENIOR_ANALYST, read("raw")),
            ),
            Role(NAMES.human("bob"), login=True, member_of=(ENGINEER,)),
            Role(NAMES.human("carol"), login=True, member_of=(ANALYST,)),
            Role(NAMES.human("dana"), login=True),
            catalog_create_role(NAMES, CATALOG),
            Role(
                PIPELINE,
                login=True,
                hashed_password=hash_password("s3cret", PIPELINE, connection),
                member_of=(CREATE,),
            ),
        ),
        # dana decides who reads and writes finance, without that access itself.
        membership_admins={
            NAMES.human("dana"): (read("finance"), write("finance")),
        },
        catalogs=(
            Catalog(
                name=CATALOG,
                grants=(catalog_create_grant(NAMES, CATALOG),),
                schemas=tuple(
                    read_write_schema(NAMES, CATALOG, schema, owner=PIPELINE)
                    for schema in SCHEMAS
                ),
            ),
        ),
    )


def drifted_state(cluster: Cluster) -> ClusterState:
    """A made-up state, as if it had been read: the cluster as it is declared, and
    then changed by hand in a few places. Nothing is read from a real cluster."""
    alice, bob = NAMES.human("alice"), NAMES.human("bob")
    leftover, contractor = NAMES.group("leftover"), NAMES.human("contractor")
    # A role that was read never has a password, and bob does not exist yet.
    roles = {
        role.name: replace(role, hashed_password=None)
        for role in cluster.roles
        if role.name != bob
    }
    # alice got a connection limit, write access to raw, and lost senior_analyst.
    roles[alice] = replace(
        roles[alice],
        unlimited_connections=False,
        connection_limit=3,
        member_of=(read("raw"), write("raw")),
    )
    # Two roles that are not declared. The contractor owns a table, can log in and
    # reads raw.
    roles[leftover] = Role(leftover)
    roles[contractor] = Role(contractor, login=True, member_of=(read("raw"),))

    # The schemas raw and marts exist, with what is declared for them; finance does
    # not exist yet.
    declared = {
        schema.name: schema
        for catalog in cluster.catalogs
        for schema in catalog.schemas
    }
    raw, marts = declared["raw"], declared["marts"]
    orders, events = RelationName("raw", "orders"), RelationName("raw", "events")
    sales = RelationName("marts", "sales")
    truncate = frozenset({TablePrivilege.TRUNCATE})
    return ClusterState(
        prefix=NAMES.prefix,
        host="db.example.com",
        port=5432,
        roles=roles,
        owned_objects={
            contractor: ("sequence raw.imports_id_seq", "table raw.imports")
        },
        roles_used_in_other_catalogs=frozenset(),
        other_roles=frozenset({RoleName("postgres")}),
        catalog=CATALOG,
        # The leftover role may connect, which nothing declares.
        catalog_grants=(
            *cluster.catalogs[0].grants,
            CatalogGrant(frozenset({CatalogPrivilege.CONNECT}), leftover),
        ),
        schemas=frozenset({"raw", "marts"}),
        # The leftover role may create tables in raw.
        schema_grants={
            "raw": (
                *raw.grants,
                SchemaGrant(frozenset({SchemaPrivilege.CREATE}), leftover),
            ),
            "marts": marts.grants,
        },
        tables=frozenset({orders, events, sales}),
        sequences=frozenset(),
        # The readers of raw may empty the orders table, and nobody has been
        # granted anything on the new table marts.sales.
        table_grants={
            orders: (*raw.table_grants, TableGrant(truncate, read("raw"))),
            events: raw.table_grants,
        },
        sequence_grants={},
        default_table_grants={
            DefaultPrivilegesKey("raw", PIPELINE): raw.table_grants,
            DefaultPrivilegesKey("marts", PIPELINE): marts.table_grants,
        },
        default_sequence_grants={
            DefaultPrivilegesKey("raw", PIPELINE): raw.sequence_grants,
            DefaultPrivilegesKey("marts", PIPELINE): marts.sequence_grants,
        },
    )


# What drift creates in the cluster that is not declared.
LEFTOVER = NAMES.group("leftover")
LEFTOVER_GRANT = CatalogGrant(frozenset({CatalogPrivilege.CONNECT}), LEFTOVER)


def drift_roles(cluster: Cluster) -> list[Role]:
    """The roles drift creates, in the order to create them: the two raw roles as
    they are declared, a role nothing declares, and alice with a connection limit
    and write access to raw, neither of which is declared."""
    by_name = {role.name: role for role in cluster.roles}
    alice = replace(
        by_name[NAMES.human("alice")],
        unlimited_connections=False,
        connection_limit=3,
        member_of=(write("raw"),),
    )
    return [by_name[read("raw")], by_name[write("raw")], Role(LEFTOVER), alice]


def role_exists(connection: psycopg.Connection, name: RoleName) -> bool:
    found = connection.execute(
        "SELECT FROM pg_roles WHERE rolname = %s", (name,)
    ).fetchone()
    return found is not None


def drift(cluster: Cluster, connection: psycopg.Connection) -> None:
    """Safe to run again: a role that is already there is left as it is, and then
    nothing is printed for it."""
    statements: list[sql.Composed] = []
    for role in drift_roles(cluster):
        if role_exists(connection, role.name):
            continue
        statements += role.create_statements()
        if role.name == LEFTOVER:
            statements.append(LEFTOVER_GRANT.grant_statement(CATALOG))
    for statement in statements:
        show(statement.as_string())
        connection.execute(statement)


def clean(cluster: Cluster, connection: psycopg.Connection) -> None:
    """Takes away what drift created, as far as it is still there."""
    for role in reversed(drift_roles(cluster)):
        if not role_exists(connection, role.name):
            continue
        statements = list(DropRole(role.name).statements)
        if role.name == LEFTOVER:
            statements.insert(0, LEFTOVER_GRANT.revoke_statement(CATALOG))
        for statement in statements:
            show(statement.as_string())
            connection.execute(statement)


def show(text: str = "") -> None:
    """Prints each row with the time in front, written like the log lines write it."""
    for row in text.split("\n"):
        print(f"{timestamp(datetime.now(), sys.stdout.isatty())} {row}")


def print_access(cluster: Cluster, role: RoleName) -> None:
    show(access_tree(cluster, role))
    show()
    show("Ends up with:")
    roles = cluster.effective_roles(role)
    if CREATE in roles:
        show(f"    {CATALOG}: create schemas, and own what it creates")
    for schema in SCHEMAS:
        role_type = highest_role_type(NAMES, roles, CATALOG, schema)
        if role_type is not None:
            show(f"    {CATALOG}.{schema}: {role_type}")
    show()


def describe(role: Role) -> str:
    """One short row for a role, in place of its long CREATE ROLE statement: only
    what is not the default."""
    details: list[str] = []
    if role.login:
        details.append("can log in")
    if role.hashed_password is not None:
        details.append("has a password")
    if role.member_of:
        details.append(f"a member of {', '.join(role.member_of)}")
    if not details:
        return f"role {role.name}"
    return f"role {role.name}: {', '.join(details)}"


def print_statements(cluster: Cluster) -> None:
    """In the same sections as a plan: the cluster's roles, under the cluster each
    catalog, and under that each schema. A role is described; a grant is the statement itself."""
    colour = sys.stdout.isatty()
    show(coloured("Cluster", Colour.BLUE) if colour else "Cluster")
    for role in cluster.roles_in_creation_order():
        show(f"  {describe(role)}")
    for catalog in cluster.catalogs:
        show()
        heading = f"  Catalog {catalog.name}"
        show(coloured(heading, Colour.LIGHT_BLUE) if colour else heading)
        for statement in catalog.grant_catalog_statements():
            show(f"    {statement.as_string()}")
        for schema in catalog.schemas:
            show()
            show(f"    Schema {schema.name}")
            for statement in schema.grant_statements():
                show(f"      {statement.as_string()}")


if __name__ == "__main__":
    setup_logging(CONFIG)
    with psycopg.connect() as connection:
        cluster = example_cluster(connection)
        if sys.argv[1:] == ["plan"]:
            state = read_cluster_state(CONFIG, connection)  # only reads
            show(Plan.make(cluster, state).text(colour=sys.stdout.isatty()))
        elif sys.argv[1:] == ["drift"]:
            drift(cluster, connection)
        elif sys.argv[1:] == ["clean"]:
            clean(cluster, connection)
        elif sys.argv[1:] == ["demo"]:
            plan = Plan.make(cluster, drifted_state(cluster))
            show(plan.text(colour=sys.stdout.isatty()))
        elif sys.argv[1:]:
            for name in sys.argv[1:]:
                print_access(cluster, RoleName(name))
        else:
            print_statements(cluster)
