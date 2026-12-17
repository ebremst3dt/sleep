"""Run without arguments to print the roles and the grant statements for the example
cluster, or with
role names to print what each of those roles has access to, or with the word tree
to print the access tree of every role that can log in, or with the word plan
to print what reconciling the roles with the server would do, or with the word demo
to print a plan against a made-up cluster that has drifted, so that every kind of
change shows up, removals too:

    python3 example.py slp_local_dev_human_alice slp_local_dev_human_bob
    python3 example.py tree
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
catalog, then, once the pipeline has created the schemas, the grants on those.
"""

from dataclasses import replace
from datetime import UTC, datetime
import sys
import psycopg
from psycopg import sql
from api.cluster import ClusterDeclaration
from api.config import Config
from api.logs import Colour, coloured, setup_logging, timestamp
from api.reconciling.planning.catalog_plan import CatalogPlan
from api.reconciling.planning.cluster_role_plan import ClusterRolePlan
from api.reconciling.planning.drop_role_plan import DropRolePlan
from api.reconciling.planning.revoke_all_plan import RevokeAllPlan
from api.reconciling.planning.text import plans_text
from api.reconciling.reading.read import read_catalog_state, read_cluster_state
from api.reconciling.reading.state import (
    CatalogState,
    ClusterState,
    DefaultPrivilegesKey,
    RelationName,
)
from api.reconciling.writing.change import DropRole
from shared.postgres.catalog import Catalog, CatalogGrant, CatalogPrivilege
from shared.postgres.grants import TableGrant, TablePrivilege
from shared.postgres.password import hash_password
from shared.postgres.role import Role, RoleName
from shared.postgres.schema import SchemaGrant, SchemaPrivilege
from shared.role_names import RoleNames, RoleType
from shared.schema_roles import (
    catalog_create_grant,
    catalog_create_role,
    read_write_schema,
    schema_roles,
)
from visualization.access import access_tree, highest_role_type

CLUSTER = "local"
CATALOG = "warehouse"
SCHEMAS = ("raw", "marts", "finance")

# Unless the RK_ environment variables say otherwise, every role starts with
# slp_local_dev_, and a role that can log in continues with human_ or serviceacc_.
CONFIG = Config()
NAMES = RoleNames(config=CONFIG, cluster=CLUSTER)

EMPLOYEE = NAMES.group(name="employee")
ANALYST = NAMES.group(name="analyst")
SENIOR_ANALYST = NAMES.group(name="senior_analyst")
ENGINEER = NAMES.group(name="engineer")
# Service account that creates the schemas and their tables.
PIPELINE = NAMES.service_account(name="pipeline")
CREATE = NAMES.catalog_create(catalog=CATALOG)


def read(schema: str) -> RoleName:
    return NAMES.schema(catalog=CATALOG, schema=schema, role_type=RoleType.READ)


def write(schema: str) -> RoleName:
    return NAMES.schema(catalog=CATALOG, schema=schema, role_type=RoleType.WRITE)


# Every membership has an end date, or the store does not save it.
ENDS = datetime(2029, 12, 31, 23, tzinfo=UTC)  # when that day is over in Stockholm


def ending(role: Role) -> Role:
    return replace(role, member_until={parent: ENDS for parent in role.member_of})


def example_declaration(connection: psycopg.Connection) -> ClusterDeclaration:
    return ClusterDeclaration(
        name=CLUSTER,
        config=CONFIG,
        roles=(
            *(
                role
                for schema in SCHEMAS
                for role in schema_roles(names=NAMES, catalog=CATALOG, schema=schema)
            ),
            # Three levels: senior_analyst is an analyst, an analyst is an employee.
            ending(role=Role(name=EMPLOYEE, member_of=(read(schema="marts"),))),
            ending(
                role=Role(name=ANALYST, member_of=(EMPLOYEE, read(schema="finance")))
            ),
            ending(
                role=Role(
                    name=SENIOR_ANALYST, member_of=(ANALYST, write(schema="finance"))
                )
            ),
            ending(
                role=Role(
                    name=ENGINEER,
                    member_of=(EMPLOYEE, read(schema="raw"), write(schema="marts")),
                )
            ),
            ending(
                role=Role(
                    name=NAMES.human(name="alice"),
                    login=True,
                    member_of=(SENIOR_ANALYST, read(schema="raw")),
                )
            ),
            ending(
                role=Role(
                    name=NAMES.human(name="bob"), login=True, member_of=(ENGINEER,)
                )
            ),
            ending(
                role=Role(
                    name=NAMES.human(name="carol"), login=True, member_of=(ANALYST,)
                )
            ),
            Role(name=NAMES.human(name="dana"), login=True),
            catalog_create_role(names=NAMES, catalog=CATALOG),
            ending(
                role=Role(
                    name=PIPELINE,
                    login=True,
                    hashed_password=hash_password(
                        password="s3cret", role=PIPELINE, connection=connection
                    ),
                    member_of=(CREATE,),
                )
            ),
        ),
        # dana decides who reads and writes finance, without that access itself.
        membership_admins={
            NAMES.human(name="dana"): (read(schema="finance"), write(schema="finance")),
        },
        catalogs=(
            Catalog(
                name=CATALOG,
                grants=(catalog_create_grant(names=NAMES, catalog=CATALOG),),
                schemas=tuple(
                    read_write_schema(
                        names=NAMES, catalog=CATALOG, schema=schema, owner=PIPELINE
                    )
                    for schema in SCHEMAS
                ),
            ),
        ),
    )


def drifted_states(
    declaration: ClusterDeclaration,
) -> tuple[ClusterState, CatalogState]:
    """Made-up states, as if they had been read: the cluster as it is declared, and
    then changed by hand in a few places. Nothing is read from a real cluster."""
    alice, bob = NAMES.human(name="alice"), NAMES.human(name="bob")
    leftover, contractor = NAMES.group(name="leftover"), NAMES.human(name="contractor")
    # A role that was read never has a password or end dates, and bob does not exist yet.
    roles = {
        role.name: replace(role, hashed_password=None, member_until={})
        for role in declaration.roles
        if role.name != bob
    }
    # alice got a connection limit, write access to raw, and lost senior_analyst.
    roles[alice] = replace(
        roles[alice],
        unlimited_connections=False,
        connection_limit=3,
        member_of=(read(schema="raw"), write(schema="raw")),
    )
    # Two roles that are not declared. The contractor owns a table, can log in and
    # reads raw.
    roles[leftover] = Role(name=leftover)
    roles[contractor] = Role(
        name=contractor, login=True, member_of=(read(schema="raw"),)
    )

    # The schemas raw and marts exist, with what is declared for them; finance does
    # not exist yet.
    declared = {
        schema.name: schema
        for catalog in declaration.catalogs
        for schema in catalog.schemas
    }
    raw, marts = declared["raw"], declared["marts"]
    orders, events = (
        RelationName(schema="raw", name="orders"),
        RelationName(schema="raw", name="events"),
    )
    sales = RelationName(schema="marts", name="sales")
    truncate = frozenset({TablePrivilege.TRUNCATE})
    cluster_state = ClusterState(
        prefix=NAMES.prefix,
        roles=roles,
        owned_objects={
            contractor: ("sequence raw.imports_id_seq", "table raw.imports")
        },
        owned_in_catalog={
            contractor: ("sequence raw.imports_id_seq", "table raw.imports")
        },
        catalogs_used={
            leftover: frozenset({CATALOG}),
            contractor: frozenset({CATALOG}),
        },
        other_roles=frozenset({RoleName("postgres")}),
    )
    catalog_state = CatalogState(
        prefix=NAMES.prefix,
        catalog=CATALOG,
        # The leftover role may connect, which nothing declares.
        catalog_grants=(
            *declaration.catalogs[0].grants,
            CatalogGrant(
                privileges=frozenset({CatalogPrivilege.CONNECT}), grantee=leftover
            ),
        ),
        schemas=frozenset({"raw", "marts"}),
        # The leftover role may create tables in raw.
        schema_grants={
            "raw": (
                *raw.grants,
                SchemaGrant(
                    privileges=frozenset({SchemaPrivilege.CREATE}), grantee=leftover
                ),
            ),
            "marts": marts.grants,
        },
        tables=frozenset({orders, events, sales}),
        sequences=frozenset(),
        # The readers of raw may empty the orders table, and nobody has been
        # granted anything on the new table marts.sales.
        table_grants={
            orders: (
                *raw.table_grants,
                TableGrant(privileges=truncate, grantee=read(schema="raw")),
            ),
            events: raw.table_grants,
        },
        sequence_grants={},
        default_table_grants={
            DefaultPrivilegesKey(schema="raw", creator=PIPELINE): raw.table_grants,
            DefaultPrivilegesKey(schema="marts", creator=PIPELINE): marts.table_grants,
        },
        default_sequence_grants={
            DefaultPrivilegesKey(schema="raw", creator=PIPELINE): raw.sequence_grants,
            DefaultPrivilegesKey(
                schema="marts", creator=PIPELINE
            ): marts.sequence_grants,
        },
    )
    return cluster_state, catalog_state


# What drift creates in the cluster that is not declared.
LEFTOVER = NAMES.group(name="leftover")
LEFTOVER_GRANT = CatalogGrant(
    privileges=frozenset({CatalogPrivilege.CONNECT}), grantee=LEFTOVER
)


def drift_roles(declaration: ClusterDeclaration) -> list[Role]:
    """The roles drift creates, in the order to create them: the two raw roles as
    they are declared, a role nothing declares, and alice with a connection limit
    and write access to raw, neither of which is declared."""
    by_name = {role.name: role for role in declaration.roles}
    alice = replace(
        by_name[NAMES.human(name="alice")],
        unlimited_connections=False,
        connection_limit=3,
        member_of=(write(schema="raw"),),
        member_until={},
    )
    return [
        by_name[read(schema="raw")],
        by_name[write(schema="raw")],
        Role(name=LEFTOVER),
        alice,
    ]


def role_exists(connection: psycopg.Connection, name: RoleName) -> bool:
    found = connection.execute(
        "SELECT FROM pg_roles WHERE rolname = %s", (name,)
    ).fetchone()
    return found is not None


def drift(declaration: ClusterDeclaration, connection: psycopg.Connection) -> None:
    """Safe to run again: a role that is already there is left as it is, and then
    nothing is printed for it."""
    statements: list[sql.Composed] = []
    for role in drift_roles(declaration=declaration):
        if role_exists(connection=connection, name=role.name):
            continue
        statements += role.create_statements()
        if role.name == LEFTOVER:
            statements.append(LEFTOVER_GRANT.grant_statement(catalog=CATALOG))
    for statement in statements:
        show(text=statement.as_string())
        connection.execute(statement)


def clean(declaration: ClusterDeclaration, connection: psycopg.Connection) -> None:
    """Takes away what drift created, as far as it is still there."""
    for role in reversed(drift_roles(declaration=declaration)):
        if not role_exists(connection=connection, name=role.name):
            continue
        statements = list(DropRole(name=role.name).statements)
        if role.name == LEFTOVER:
            statements.insert(0, LEFTOVER_GRANT.revoke_statement(catalog=CATALOG))
        for statement in statements:
            show(text=statement.as_string())
            connection.execute(statement)


def show(text: str = "") -> None:
    """Prints each row with the time in front, written like the log lines write it."""
    for row in text.split("\n"):
        print(f"{timestamp(moment=datetime.now(), colour=sys.stdout.isatty())} {row}")


def print_access(declaration: ClusterDeclaration, role: RoleName) -> None:
    show(text=access_tree(declaration=declaration, role=role))
    show()
    show(text="Ends up with:")
    roles = declaration.effective_roles(role=role)
    if CREATE in roles:
        show(text=f"    {CATALOG}: create schemas, and own what it creates")
    for schema in SCHEMAS:
        role_type = highest_role_type(
            names=NAMES, roles=roles, catalog=CATALOG, schema=schema
        )
        if role_type is not None:
            show(text=f"    {CATALOG}.{schema}: {role_type}")
    show()


def print_access_trees(declaration: ClusterDeclaration) -> None:
    for role in declaration.roles:
        if role.login:
            show(text=access_tree(declaration=declaration, role=role.name))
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


def print_statements(declaration: ClusterDeclaration) -> None:
    """In the same sections as a plan: the cluster's roles, under the cluster each
    catalog, and under that each schema. A role is described; a grant is the statement itself."""
    colour = sys.stdout.isatty()
    show(text=coloured(text="Cluster", colour=Colour.BLUE) if colour else "Cluster")
    for role in declaration.cluster_role_declaration.roles_in_creation_order():
        show(text=f"  {describe(role=role)}")
    for catalog in declaration.catalogs:
        show()
        heading = f"  Catalog {catalog.name}"
        show(
            text=coloured(text=heading, colour=Colour.LIGHT_BLUE) if colour else heading
        )
        for statement in catalog.grant_catalog_statements():
            show(text=f"    {statement.as_string()}")
        for schema in catalog.schemas:
            show()
            show(text=f"    Schema {schema.name}")
            for statement in schema.grant_statements():
                show(text=f"      {statement.as_string()}")


def print_plans(
    declaration: ClusterDeclaration,
    cluster_state: ClusterState,
    catalog_state: CatalogState,
) -> None:
    """What reconciling the cluster would do, with the same states for all of it."""
    cluster_role_declaration = declaration.cluster_role_declaration
    (catalog,) = declaration.catalogs
    plans = (
        ClusterRolePlan.make(
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
        ),
        CatalogPlan.make(
            catalog=catalog,
            catalog_state=catalog_state,
            role_names=NAMES,
        ),
        RevokeAllPlan.make(
            catalog=CATALOG,
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
        ),
        DropRolePlan.make(
            connected_catalog=CATALOG,
            cluster_role_declaration=cluster_role_declaration,
            cluster_state=cluster_state,
            cleared_catalogs=[CATALOG],
        ),
    )
    show(text=plans_text(plans=plans, colour=sys.stdout.isatty()))


if __name__ == "__main__":
    setup_logging(config=CONFIG)
    with psycopg.connect() as connection:
        declaration = example_declaration(connection=connection)
        if sys.argv[1:] == ["plan"]:
            # Only reads.
            cluster_state = read_cluster_state(
                names=NAMES,
                postgres_version=CONFIG.postgres_version,
                connection=connection,
            )
            catalog_state = read_catalog_state(
                names=NAMES,
                postgres_version=CONFIG.postgres_version,
                connection=connection,
            )
            print_plans(
                declaration=declaration,
                cluster_state=cluster_state,
                catalog_state=catalog_state,
            )
        elif sys.argv[1:] == ["tree"]:
            print_access_trees(declaration=declaration)
        elif sys.argv[1:] == ["drift"]:
            drift(declaration=declaration, connection=connection)
        elif sys.argv[1:] == ["clean"]:
            clean(declaration=declaration, connection=connection)
        elif sys.argv[1:] == ["demo"]:
            cluster_state, catalog_state = drifted_states(declaration=declaration)
            print_plans(
                declaration=declaration,
                cluster_state=cluster_state,
                catalog_state=catalog_state,
            )
        elif sys.argv[1:]:
            for name in sys.argv[1:]:
                print_access(declaration=declaration, role=RoleName(name))
        else:
            print_statements(declaration=declaration)
