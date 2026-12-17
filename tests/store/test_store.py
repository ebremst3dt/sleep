"""What is declared, stored and reconciled, through the routes of the API and the timer.
Each test starts with the cluster local in the store and nothing in PostgreSQL."""

from __future__ import annotations
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from fastapi import HTTPException
import psycopg
import pytest
from api import app as api
from config import Config
from postgres.catalog import Catalog
from postgres.cluster import Cluster, ClusterDeclaration, ClusterRoleDeclaration
from postgres.password import hash_password
from postgres.role import Role
from postgres.schema import Schema
from reconciling.reconcile import reconcile_platform
from store.clusters_file import managed_cluster, managed_clusters
from reconciling import reconcile
from store.results import (
    ReconcileClusterResult,
    ReconcilePlatformResult,
    ReconcileClusterRoleResult,
    Steps,
)
from store.store import Store
from tests.browser.cluster import CATALOG, ENDS, PIPELINE, example_declaration
from tests.pome_notation.examples import RAW_READ, name

ALICE, VERA = name(short="human_alice"), name(short="human_vera")
ANALYST, ENGINEER = name(short="analyst"), name(short="engineer")


def example() -> ClusterDeclaration:
    declaration = example_declaration(people={"human_alice": ("analyst",)})
    return replace(
        declaration, config=Config(), membership_admins={ENGINEER: (RAW_READ,)}
    )


def local_cluster(port: int) -> Cluster:
    return Cluster.at(name="local", host="127.0.0.1", port=port)


@pytest.fixture(autouse=True)
def stored(port: int) -> None:
    with Store.connect(config=Config()) as store:
        store.create_tables()
        store.track_clusters(clusters=[local_cluster(port=port)])
        store.save_cluster_declaration(cluster_declaration=example())


def check_timers() -> ReconcilePlatformResult:
    with Store.connect(config=Config()) as store:
        return reconcile_platform(store=store, clusters=managed_clusters(store=store))


def human(**fields: object) -> Role:
    return replace(Role(name=VERA, login=True), **fields)


def declared(role: str) -> Role | None:
    return next(
        (each for each in api.list_roles(cluster_name="local") if each.name == role),
        None,
    )


def in_cluster(role: str) -> bool:
    with psycopg.connect() as connection:
        found = connection.execute("SELECT FROM pg_roles WHERE rolname = %s", (role,))
        return found.fetchone() is not None


def successes(result: ReconcileClusterResult) -> list[bool]:
    steps = (result.roles, *result.catalogs, result.cleanup)
    return [step.success for step in steps if step is not None]


def changes(result: ReconcileClusterResult | Steps) -> list[str]:
    steps = (result.roles, *result.catalogs, result.cleanup)
    plans = [step.plan for step in steps if step is not None]
    return [
        change.description
        for plan in plans
        if plan is not None
        for change in plan.changes
    ]


def assert_only_roles_failed(result: ReconcileClusterResult) -> None:
    assert not result.roles.success
    assert (result.catalogs, result.cleanup) == ((), None)


def write_clusters_file(
    folder: Path, monkeypatch: pytest.MonkeyPatch, lines: tuple[str, ...]
) -> None:
    file = folder / "clusters"
    file.write_text("\n".join(lines))
    monkeypatch.setenv("RK_CLUSTERS_FILE", str(file))


def test_what_is_saved_is_loaded(port: int) -> None:
    expected = example()
    with Store.connect(config=Config()) as store:
        loaded = store.get_cluster_declaration(cluster=local_cluster(port=port))
    assert {role.name: role for role in loaded.roles} == {
        role.name: role for role in expected.roles
    }
    assert loaded.membership_admins == expected.membership_admins
    (catalog,), (expected_catalog,) = loaded.catalogs, expected.catalogs
    assert catalog.grants == expected_catalog.grants
    assert {schema.name: schema for schema in catalog.schemas} == {
        schema.name: schema for schema in expected_catalog.schemas
    }


def test_saving_again_replaces_the_declaration_and_keeps_the_settings(
    port: int,
) -> None:
    api.put_reconcile_interval(cluster_name="local", minutes=30)
    declaration = example()
    without_alice = tuple(role for role in declaration.roles if role.name != ALICE)
    with Store.connect(config=Config()) as store:
        store.save_cluster_declaration(
            cluster_declaration=replace(declaration, roles=without_alice)
        )
    assert declared(role=ALICE) is None
    assert declared(role=ANALYST) is not None
    (local,) = api.list_clusters()
    assert (local.host, local.port) == ("127.0.0.1", port)
    assert local.reconcile_minutes == 30


def test_a_membership_without_an_end_is_not_saved() -> None:
    role = human(member_of=(ANALYST,))
    with pytest.raises(HTTPException) as refused:
        api.put_role(cluster_name="local", role_name=VERA, role=role)
    assert refused.value.status_code == 409
    assert declared(role=VERA) is None


def test_a_platform_only_sees_its_own_clusters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RK_PLATFORM_NAME", "another")
    assert api.get_platform().name == "another"
    assert api.get_platform().clusters == []
    for call in (
        lambda: api.list_roles(cluster_name="local"),
        lambda: api.put_reconcile_interval(cluster_name="local", minutes=30),
        lambda: api.put_role(cluster_name="local", role_name=VERA, role=human()),
        lambda: api.remove_role(cluster_name="local", role_name=ALICE),
        lambda: api.reconcile_now(cluster_name="local"),
    ):
        with pytest.raises(HTTPException) as refused:
            call()
        assert refused.value.status_code == 404
    with Store.connect(config=Config()) as store:
        cluster = local_cluster(port=1)
        store.track_clusters(clusters=[cluster])
        assert not store.cluster_due_for_reconcile(cluster=cluster)
        with pytest.raises(LookupError, match="has no cluster named 'local'"):
            store.settings(cluster=cluster)
        with pytest.raises(LookupError, match="has no cluster named 'local'"):
            store.get_cluster_declaration(cluster=cluster)
        with pytest.raises(LookupError, match="has no cluster named 'local'"):
            store.save_cluster_declaration(cluster_declaration=example())


def test_a_role_is_declared_changed_and_removed() -> None:
    api.put_role(
        cluster_name="local",
        role_name=VERA,
        role=human(member_of=(ANALYST,), member_until={ANALYST: ENDS}),
    )
    role = declared(role=VERA)
    assert role is not None
    assert role.member_until == {ANALYST: ENDS}
    api.put_role(cluster_name="local", role_name=VERA, role=human(comment="changed"))
    role = declared(role=VERA)
    assert role is not None
    assert (role.comment, role.member_of) == ("changed", ())
    api.remove_role(cluster_name="local", role_name=VERA)
    assert declared(role=VERA) is None


def test_a_password_stays_when_the_role_is_saved_without_one() -> None:
    declaration = example()
    with Store.connect(config=Config()) as store:
        hashed = hash_password(
            connection=store.connection, role=ALICE, password="correct horse"
        )
        roles = tuple(
            replace(role, hashed_password=hashed) if role.name == ALICE else role
            for role in declaration.roles
        )
        store.save_cluster_declaration(
            cluster_declaration=replace(declaration, roles=roles)
        )
    api.put_role(
        cluster_name="local", role_name=ALICE, role=Role(name=ALICE, login=True)
    )
    role = declared(role=ALICE)
    assert role is not None
    assert role.hashed_password == hashed


def test_several_roles_are_all_saved_or_none() -> None:
    other = name(short="human_ivar")
    circular = [
        human(),
        Role(name=other, login=True, member_of=(other,), member_until={other: ENDS}),
    ]
    with pytest.raises(HTTPException) as refused:
        api.put_roles(cluster_name="local", roles=circular)
    assert refused.value.status_code == 409
    assert declared(role=VERA) is None
    together = [
        human(member_of=(other,), member_until={other: ENDS}),
        Role(name=other, login=True),
    ]
    api.put_roles(cluster_name="local", roles=together)
    assert declared(role=VERA) is not None


def test_an_undeclared_parent_is_refused() -> None:
    parent = name(short="unknown")
    with pytest.raises(HTTPException, match="not declared"):
        api.put_role(
            cluster_name="local",
            role_name=VERA,
            role=human(member_of=(parent,), member_until={parent: ENDS}),
        )
    assert declared(role=VERA) is None


def test_removing_a_role_that_cannot_be() -> None:
    with pytest.raises(HTTPException) as owner:
        api.remove_role(cluster_name="local", role_name=PIPELINE)
    assert owner.value.status_code == 409
    with pytest.raises(HTTPException) as unknown:
        api.remove_role(cluster_name="local", role_name=VERA)
    assert unknown.value.status_code == 404
    assert declared(role=PIPELINE) is not None


def test_a_cluster_is_saved_only_once_it_is_tracked() -> None:
    other = replace(
        example(), name="other", roles=(), catalogs=(), membership_admins={}
    )
    with Store.connect(config=Config()) as store:
        with pytest.raises(LookupError, match="has no cluster named 'other'"):
            store.save_cluster_declaration(cluster_declaration=other)
        store.track_clusters(clusters=[Cluster.at(name="other", host="db", port=5432)])
        store.save_cluster_declaration(cluster_declaration=other)
        assert [each.name for each in store.all_settings()] == ["local", "other"]


def test_the_interval() -> None:
    assert (
        api.put_reconcile_interval(cluster_name="local", minutes=30).reconcile_minutes
        == 30
    )
    with pytest.raises(HTTPException) as refused:
        api.put_reconcile_interval(cluster_name="local", minutes=1)
    assert refused.value.status_code == 422
    assert api.put_reconcile_interval(cluster_name="local").reconcile_minutes is None


def test_a_reconcile_does_what_the_plan_said() -> None:
    planned = api.plan_cluster(cluster_name="local")
    assert planned.cleanup is not None
    for step in (planned.roles, *planned.catalogs, planned.cleanup):
        assert (step.success, step.error) == (True, None)
    assert not in_cluster(role=ALICE)
    assert api.list_reconcile_results() == []
    first = api.reconcile_now(cluster_name="local")
    assert successes(result=first) == [True] * 3
    assert first.roles is not None and first.roles.plan == planned.roles.plan
    assert [step.catalog for step in first.catalogs] == [CATALOG]
    assert first.catalogs[0].plan == planned.catalogs[0].plan
    assert in_cluster(role=ALICE)
    assert first.finished_at is not None
    second = api.reconcile_now(cluster_name="local")
    assert changes(result=second) == []
    assert api.list_reconcile_results(cluster="local") == [second, first]
    assert api.list_reconcile_results(cluster="other") == []
    assert api.list_reconcile_results(limit=1) == [second]


def test_a_catalog_that_cannot_be_reached_is_recorded_and_the_next_goes_on() -> None:
    with psycopg.connect() as connection:
        connection.execute(
            "INSERT INTO zzz_store.catalog (cluster, name) VALUES ('local', 'absent')"
        )
    result = api.reconcile_now(cluster_name="local")
    absent, warehouse = result.catalogs
    assert (absent.catalog, absent.success) == ("absent", False)
    assert "absent" in (absent.error or "")
    assert absent.plan is None
    assert (warehouse.catalog, warehouse.success) == (CATALOG, True)
    assert result.cleanup is not None
    assert result.cleanup.success


def test_the_only_table_creator_of_a_schema_cannot_be_deleted() -> None:
    declaration = example()
    schema = Schema(name="loose", owner=None, table_creators=(ALICE,))
    with Store.connect(config=Config()) as store:
        store.save_cluster_declaration(
            cluster_declaration=replace(
                declaration,
                catalogs=(
                    *declaration.catalogs,
                    Catalog(name="extra", schemas=(schema,)),
                ),
            )
        )
    with pytest.raises(HTTPException, match="needs an owner") as refused:
        api.remove_role(cluster_name="local", role_name=ALICE)
    assert refused.value.status_code == 409
    assert ALICE in [role.name for role in api.list_roles(cluster_name="local")]


def test_an_edit_during_a_reconcile_waits_for_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Else the catalogs would grant to a role that the roles step did not create."""
    reconcile_cluster_roles = reconcile.reconcile_cluster_roles

    def edit_after_the_roles(
        cluster: Cluster, cluster_role_declaration: ClusterRoleDeclaration
    ) -> ReconcileClusterRoleResult:
        result = reconcile_cluster_roles(
            cluster=cluster, cluster_role_declaration=cluster_role_declaration
        )
        with psycopg.connect() as connection:
            connection.execute(
                "INSERT INTO zzz_store.catalog (cluster, name) VALUES ('local', 'new')"
            )
        return result

    with monkeypatch.context() as patch:
        patch.setattr(reconcile, "reconcile_cluster_roles", edit_after_the_roles)
        during = api.reconcile_now(cluster_name="local")
    after = api.reconcile_now(cluster_name="local")
    assert [step.catalog for step in during.catalogs] == [CATALOG]
    assert [step.catalog for step in after.catalogs] == ["new", CATALOG]


def test_the_timer() -> None:
    (first,) = check_timers().clusters
    assert api.list_reconcile_results() == [first]
    assert check_timers().clusters == (), "it is not due yet"
    assert api.list_reconcile_results() == [first]
    with psycopg.connect() as connection:
        connection.execute(
            "UPDATE zzz_store.reconcile_result SET started_at = %s",
            (datetime.now(UTC) - timedelta(minutes=11),),
        )
    check_timers()
    assert len(api.list_reconcile_results()) == 2
    api.put_reconcile_interval(cluster_name="local")
    with psycopg.connect() as connection:
        connection.execute("DELETE FROM zzz_store.reconcile_result")
    check_timers()
    assert api.list_reconcile_results() == [], "its timer is off"


def test_clusters_of_the_file_are_added(
    port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_clusters_file(
        folder=tmp_path,
        monkeypatch=monkeypatch,
        lines=("# a comment", f"new = host=127.0.0.1 port={port}"),
    )
    check_timers()
    added, local = sorted(api.list_clusters(), key=lambda each: each.name != "new")
    assert (added.name, added.host, added.port) == ("new", "127.0.0.1", port)
    assert added.reconcile_minutes == 10
    assert local.name == "local"
    assert [result.cluster for result in api.list_reconcile_results()] == ["new"], (
        "local is not in the file"
    )
    (result,) = api.list_reconcile_results()
    assert successes(result=result) == [True] * 2, "it declares no catalog"
    with pytest.raises(HTTPException) as refused:
        api.plan_cluster(cluster_name="local")
    assert refused.value.status_code == 409


def test_a_cluster_of_the_file_that_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.put_reconcile_interval(cluster_name="local", minutes=30)
    write_clusters_file(
        folder=tmp_path,
        monkeypatch=monkeypatch,
        lines=("local = host=127.0.0.1 port=1",),
    )
    check_timers()
    (local,) = api.list_clusters()
    assert (local.port, local.reconcile_minutes) == (1, 30)
    (result,) = api.list_reconcile_results()
    assert_only_roles_failed(result=result)


def test_a_file_with_the_cluster_of_another_platform(
    port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_clusters_file(
        folder=tmp_path,
        monkeypatch=monkeypatch,
        lines=(f"local = host=127.0.0.1 port={port + 1}",),
    )
    monkeypatch.setenv("RK_PLATFORM_NAME", "another")
    check_timers()
    assert api.list_clusters() == []
    monkeypatch.setenv("RK_PLATFORM_NAME", "platform")
    assert [cluster.port for cluster in api.list_clusters()] == [port]


def test_a_declaration_with_another_config_than_the_store_is_refused() -> None:
    with Store.connect(config=Config()) as store:
        other = replace(example(), config=replace(Config(), store_schema="elsewhere"))
        with pytest.raises(ValueError, match="another config"):
            store.save_cluster_declaration(cluster_declaration=other)


def test_a_block_that_raises_saves_nothing() -> None:
    with pytest.raises(RuntimeError):
        with Store.connect(config=Config()) as store:
            store.set_reconcile_minutes(cluster="local", minutes=30)
            raise RuntimeError
    (local,) = api.list_clusters()
    assert local.reconcile_minutes == 10


def test_a_cluster_is_connected_to_with_its_uri(
    port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uri = f"postgresql://postgres@127.0.0.1:{port}/ignored?application_name=from_uri"
    write_clusters_file(
        folder=tmp_path, monkeypatch=monkeypatch, lines=(f"local = {uri}",)
    )
    # Only the URI says where the cluster is and who connects to it.
    with Store.connect(config=Config()) as store:
        cluster = managed_cluster(store=store, name="local")
    for variable in ("PGHOST", "PGPORT", "PGUSER", "PGDATABASE"):
        monkeypatch.delenv(variable)
    with cluster.connect(catalog=CATALOG) as connection:
        row = connection.execute(
            "SELECT current_database(), current_user, current_setting('application_name')"
        ).fetchone()
    assert row == (CATALOG, "postgres", "from_uri")


def test_reconciling_a_cluster_that_is_not_in_the_file_fails(
    port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_clusters_file(
        folder=tmp_path,
        monkeypatch=monkeypatch,
        lines=(f"other = host=127.0.0.1 port={port}",),
    )
    result = api.reconcile_now(cluster_name="local")
    assert_only_roles_failed(result=result)
    assert result.roles.error == "cluster 'local' is not in the clusters file"
    assert api.list_reconcile_results() == [result]


def test_reconciling_with_a_file_that_cannot_be_read_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RK_CLUSTERS_FILE", "/absent/clusters")
    result = api.reconcile_now(cluster_name="local")
    assert_only_roles_failed(result=result)
    assert "/absent/clusters" in (result.roles.error or "")
    with pytest.raises(HTTPException) as refused:
        api.plan_cluster(cluster_name="local")
    assert refused.value.status_code == 409


def test_an_older_store_keeps_its_clusters_and_timers() -> None:
    api.put_reconcile_interval(cluster_name="local", minutes=30)
    with psycopg.connect() as connection:
        connection.execute("DROP TABLE zzz_store.reconcile_step")
        connection.execute("DROP TABLE zzz_store.reconcile_result")
        connection.execute(
            "ALTER TABLE zzz_store.cluster "
            "RENAME COLUMN reconcile_minutes TO pulse_minutes"
        )
    for _ in range(2):  # it can be run again
        with Store.connect(config=Config()) as store:
            store.create_tables()
    (local,) = api.list_clusters()
    assert local.reconcile_minutes == 30
    assert declared(role=ALICE) is not None
    assert api.reconcile_now(cluster_name="local").roles.success
