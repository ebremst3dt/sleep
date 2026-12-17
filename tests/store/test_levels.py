"""What a reconcile does on the level of the cluster and on that of each catalog, for a
cluster with two declared catalogs, and what happens to a role that is not declared."""

from __future__ import annotations
from dataclasses import replace
import psycopg
from psycopg import sql
import pytest
from api import app as api
from api.cluster import Cluster
from api.config import Config
from api.storing.results import ReconcileClusterResult
from api.storing.store import Store
from shared.postgres.catalog import Catalog
from tests.browser.cluster import (
    CATALOG,
    OTHER_CATALOG,
    create_schemas,
    example_declaration,
)
from tests.pome_notation.examples import RAW_READ, name

ALICE = name(short="human_alice")
OLD = name(short="human_old")  # in PostgreSQL and not declared


@pytest.fixture(autouse=True)
def applied(port: int) -> None:
    """Two catalogs are declared, and everything declared is in PostgreSQL."""
    in_catalog(catalog="postgres", statement=f'CREATE DATABASE "{OTHER_CATALOG}"')
    declaration = replace(
        example_declaration(people={"human_alice": ("analyst",)}), config=Config()
    )
    catalogs = (*declaration.catalogs, Catalog(name=OTHER_CATALOG))
    with Store.connect(config=Config()) as store:
        store.create_tables()
        store.track_clusters(
            clusters=[Cluster.at(name="local", host="127.0.0.1", port=port)]
        )
        store.save_cluster_declaration(
            cluster_declaration=replace(declaration, catalogs=catalogs)
        )
    api.reconcile_now(cluster_name="local")
    create_schemas(dsn=f"host=127.0.0.1 port={port} user=postgres")
    result = api.reconcile_now(cluster_name="local")
    for step in (result.roles, *result.catalogs, result.cleanup):
        assert step is not None and step.success


def in_catalog(catalog: str, statement: str) -> None:
    with psycopg.connect(dbname=catalog, autocommit=True) as connection:
        connection.execute(sql.SQL(statement))  # pyright: ignore[reportArgumentType]


def make_old_role(*privileges_in: str) -> None:
    """It can log in, reads raw as a member, and has a table it may read in each of the
    catalogs."""
    in_catalog(catalog=CATALOG, statement=f"CREATE ROLE {OLD} LOGIN IN ROLE {RAW_READ}")
    for catalog in privileges_in:
        in_catalog(catalog=catalog, statement="CREATE TABLE public.loose (id int)")
        in_catalog(catalog=catalog, statement=f"GRANT SELECT ON public.loose TO {OLD}")


def old_role() -> tuple[bool, int] | None:
    """Whether it can log in, and how many roles it is a member of. None = it is gone."""
    with psycopg.connect() as connection:
        return connection.execute(
            "SELECT rolcanlogin, (SELECT count(*)::int FROM pg_auth_members "
            "WHERE member = role.oid) FROM pg_roles AS role WHERE rolname = %s",
            (OLD,),
        ).fetchone()


LOCKED = (False, 0)


def described(result: ReconcileClusterResult) -> dict[str, list[str]]:
    """The changes of each step, by what it is for."""
    assert result.cleanup is not None
    steps = {"roles": result.roles, "cleanup": result.cleanup}
    steps |= {step.catalog: step for step in result.catalogs}
    return {
        of: [] if step.plan is None else [c.description for c in step.plan.changes]
        for of, step in steps.items()
    }


def test_each_level_has_its_own_changes() -> None:
    in_catalog(catalog=CATALOG, statement=f"ALTER ROLE {ALICE} NOLOGIN")
    in_catalog(catalog=CATALOG, statement=f"REVOKE USAGE ON SCHEMA raw FROM {RAW_READ}")
    assert described(result=api.reconcile_now(cluster_name="local")) == {
        "roles": [f"alter role {ALICE}: login"],
        CATALOG: [f"grant USAGE on schema raw to {RAW_READ}"],
        OTHER_CATALOG: [],
        "cleanup": [],
    }


def test_a_schema_that_does_not_exist_is_noted_and_the_rest_goes_on() -> None:
    in_catalog(catalog=CATALOG, statement="DROP SCHEMA finance")
    in_catalog(catalog=CATALOG, statement=f"REVOKE USAGE ON SCHEMA raw FROM {RAW_READ}")
    result = api.reconcile_now(cluster_name="local")
    step = {step.catalog: step for step in result.catalogs}[CATALOG]
    assert step.success and step.plan is not None
    assert [change.description for change in step.plan.changes] == [
        f"grant USAGE on schema raw to {RAW_READ}"
    ]
    assert [(each.message, each.catalog) for each in step.plan.warnings] == [
        (
            "schema finance does not exist yet, so its grants were not planned",
            CATALOG,
        )
    ]
    # This fails if the reconcile created it.
    in_catalog(catalog=CATALOG, statement="CREATE SCHEMA finance")
    result = api.reconcile_now(cluster_name="local")
    step = {step.catalog: step for step in result.catalogs}[CATALOG]
    assert step.plan is not None and step.plan.warnings == ()
    finance_read = name(short="warehouse_finance_read")
    assert f"grant USAGE on schema finance to {finance_read}" in [
        change.description for change in step.plan.changes
    ]


def test_an_old_role_is_locked_first_and_dropped_last() -> None:
    make_old_role(CATALOG, OTHER_CATALOG)
    planned = api.plan_cluster(cluster_name="local")
    assert old_role() == (True, 1)
    result = api.reconcile_now(cluster_name="local")
    assert described(result=result) == {
        "roles": [f"lock role {OLD}", f"remove {OLD} from {RAW_READ}"],
        CATALOG: [],
        OTHER_CATALOG: [],
        "cleanup": [
            f"revoke every privilege from {OLD}",
            f"revoke every privilege from {OLD}",
            f"drop role {OLD}",
        ],
    }
    assert old_role() is None
    assert planned.cleanup is not None and result.cleanup is not None
    assert planned.cleanup.plan == result.cleanup.plan, "the plan said so before"
    assert result.cleanup.plan is not None
    where = [change.catalog for change in result.cleanup.plan.changes]
    assert where == [*sorted((CATALOG, OTHER_CATALOG)), None]


def test_an_old_role_has_no_access_when_a_catalog_fails() -> None:
    make_old_role(CATALOG, OTHER_CATALOG)
    in_catalog(
        catalog="postgres",
        statement=f'ALTER DATABASE "{OTHER_CATALOG}" ALLOW_CONNECTIONS false',
    )
    result = api.reconcile_now(cluster_name="local")
    assert [step.success for step in result.catalogs] == [
        step.catalog != OTHER_CATALOG for step in result.catalogs
    ]
    assert old_role() == LOCKED
    assert result.cleanup is not None and result.cleanup.plan is not None
    assert not result.cleanup.success
    assert (result.cleanup.error or "").startswith(f"catalog {OTHER_CATALOG}: ")
    assert [change.catalog for change in result.cleanup.plan.changes] == [CATALOG]
    assert [warning.message for warning in result.cleanup.plan.warnings] == [
        f"role {OLD} holds privileges in catalog {OTHER_CATALOG}, so it is not dropped"
    ]
    in_catalog(
        catalog="postgres",
        statement=f'ALTER DATABASE "{OTHER_CATALOG}" ALLOW_CONNECTIONS true',
    )
    api.reconcile_now(cluster_name="local")
    assert old_role() is None


def test_an_old_role_with_privileges_in_an_undeclared_catalog_stays_locked() -> None:
    make_old_role("postgres", "store")
    try:
        result = api.reconcile_now(cluster_name="local")
        assert result.cleanup is not None and result.cleanup.plan is not None
        assert result.cleanup.plan.changes == ()
        (warning,) = result.cleanup.plan.warnings
        assert "in catalog store, so it is not dropped" in warning.message
        assert old_role() == LOCKED
    finally:
        in_catalog(catalog="postgres", statement="DROP TABLE public.loose")


def test_an_old_role_that_owns_something_is_locked_and_keeps_it() -> None:
    make_old_role(CATALOG)
    in_catalog(catalog=CATALOG, statement=f"ALTER TABLE public.loose OWNER TO {OLD}")
    result = api.reconcile_now(cluster_name="local")
    assert old_role() == LOCKED
    assert result.roles.plan is not None
    (orphaned,) = result.roles.plan.orphaned_roles
    assert (orphaned.name, orphaned.owned_objects) == (
        OLD,
        (f"objects in catalog {CATALOG}",),
    )
    assert result.cleanup is not None and result.cleanup.plan is not None
    (orphaned,) = result.cleanup.plan.orphaned_roles
    assert (orphaned.name, orphaned.owned_objects) == (OLD, ("table public.loose",))
    assert result.cleanup.plan.changes == ()
    in_catalog(catalog=CATALOG, statement="SELECT FROM public.loose")  # still there
    in_catalog(catalog=CATALOG, statement="DROP TABLE public.loose")
    api.reconcile_now(cluster_name="local")
    assert old_role() is None


def test_a_change_that_postgres_refuses_fails_only_that_catalog() -> None:
    in_catalog(catalog="postgres", statement="CREATE ROLE slp_limited LOGIN CREATEROLE")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PGUSER", "slp_limited")
        in_catalog_as_owner = "GRANT ALL ON SCHEMA zzz_store TO slp_limited"
        patch.setenv("PGUSER", "postgres")
        in_catalog(catalog="store", statement=in_catalog_as_owner)
        in_catalog(
            catalog="store",
            statement="GRANT ALL ON ALL TABLES IN SCHEMA zzz_store TO slp_limited",
        )
        in_catalog(
            catalog=CATALOG, statement=f"REVOKE USAGE ON SCHEMA raw FROM {RAW_READ}"
        )
        patch.setenv("PGUSER", "slp_limited")
        result = api.reconcile_now(cluster_name="local")
    steps = {step.catalog: step for step in result.catalogs}
    assert result.roles.success
    assert not steps[CATALOG].success
    assert "permission denied" in (steps[CATALOG].error or "")
    assert steps[CATALOG].plan is not None
    assert steps[OTHER_CATALOG].success
