"""Run without arguments to print the role and grant statements for the example
cluster, or with
role names to print what each of those roles has access to, or with the word plan
to print what reconciling the roles with the server would do:

    python3 example.py zzz_dev_human_alice zzz_dev_human_bob
    python3 example.py plan

Connection settings come from the usual PG* environment variables. Nothing is
executed; the connection is only used to hash the password.

The catalog is assumed to exist. Its schemas are created by the pipeline service
account, so the statements come in the order they have to run: roles, the grant on
the catalog, then, once the pipeline has created the schemas, the grants on those.
"""

from datetime import datetime
import sys
import psycopg
from config import Config
from logs import DATE_FORMAT, setup_logging
from postgres.catalog import Catalog
from postgres.cluster import Cluster
from postgres.password import hash_password
from postgres.role import Role, RoleName
from reconcile.plan.plan import Plan
from reconcile.read.read import read_cluster_state
from role_names import RoleNames, RoleType
from schema_roles import (
    catalog_create_grant,
    catalog_create_role,
    schema_grants,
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
                schema_grants=tuple(
                    schema_grants(NAMES, CATALOG, schema, (PIPELINE,))
                    for schema in SCHEMAS
                ),
            ),
        ),
    )


def show(text: str = "") -> None:
    """Prints each row with the time in front, written like the log lines write it."""
    for row in text.split("\n"):
        print(f"[{datetime.now():{DATE_FORMAT}}] {row}")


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


def print_statements(cluster: Cluster) -> None:
    statements = [
        *cluster.create_role_statements(),
        *(s for c in cluster.catalogs for s in c.grant_catalog_statements()),
        *(s for c in cluster.catalogs for s in c.grant_schema_statements()),
    ]
    for statement in statements:
        show(statement.as_string())


if __name__ == "__main__":
    setup_logging(CONFIG)
    with psycopg.connect() as connection:
        cluster = example_cluster(connection)
        state = read_cluster_state(CONFIG, connection)  # only reads
    if sys.argv[1:] == ["plan"]:
        show(Plan.make(cluster, state).text(colour=sys.stdout.isatty()))
    elif sys.argv[1:]:
        for name in sys.argv[1:]:
            print_access(cluster, RoleName(name))
    else:
        print_statements(cluster)
