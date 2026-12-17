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
from postgres.cluster import Cluster, ClusterDeclaration
from postgres.password import hash_password
from postgres.role import Role
from reconciling.reconcile import reconcile_platform
from store.clusters_file import managed_cluster, managed_clusters
from store.runs import RunOutcome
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
        store.save_declaration(declaration=example())


def check_timers() -> None:
    with Store.connect(config=Config()) as store:
        reconcile_platform(store=store, clusters=managed_clusters(store=store))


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


def write_clusters_file(
    folder: Path, monkeypatch: pytest.MonkeyPatch, lines: tuple[str, ...]
) -> None:
    file = folder / "clusters"
    file.write_text("\n".join(lines))
    monkeypatch.setenv("RK_CLUSTERS_FILE", str(file))


def test_what_is_saved_is_loaded(port: int) -> None:
    expected = example()
    with Store.connect(config=Config()) as store:
        loaded = store.declaration(cluster=local_cluster(port=port))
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
    api.put_apply_changes(cluster_name="local", apply=True)
    api.put_pulse_interval(cluster_name="local", minutes=30)
    declaration = example()
    without_alice = tuple(role for role in declaration.roles if role.name != ALICE)
    with Store.connect(config=Config()) as store:
        store.save_declaration(declaration=replace(declaration, roles=without_alice))
    assert declared(role=ALICE) is None
    assert declared(role=ANALYST) is not None
    (local,) = api.list_clusters()
    assert (local.host, local.port) == ("127.0.0.1", port)
    assert (local.apply_changes, local.pulse_minutes) == (True, 30)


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
        lambda: api.put_apply_changes(cluster_name="local", apply=True),
        lambda: api.put_pulse_interval(cluster_name="local", minutes=30),
        lambda: api.put_role(cluster_name="local", role_name=VERA, role=human()),
        lambda: api.remove_role(cluster_name="local", role_name=ALICE),
        lambda: api.pulse_now(cluster_name="local"),
    ):
        with pytest.raises(HTTPException) as refused:
            call()
        assert refused.value.status_code == 404
    with Store.connect(config=Config()) as store:
        cluster = local_cluster(port=1)
        store.track_clusters(clusters=[cluster])
        assert not store.is_due_for_reconciliation(cluster=cluster)
        with pytest.raises(LookupError, match="has no cluster named 'local'"):
            store.settings(cluster=cluster)
        with pytest.raises(LookupError, match="has no cluster named 'local'"):
            store.declaration(cluster=cluster)
        with pytest.raises(LookupError, match="has no cluster named 'local'"):
            store.save_declaration(declaration=example())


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
        store.save_declaration(declaration=replace(declaration, roles=roles))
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
            store.save_declaration(declaration=other)
        store.track_clusters(clusters=[Cluster.at(name="other", host="db", port=5432)])
        store.save_declaration(declaration=other)
        assert [each.name for each in store.all_settings()] == ["local", "other"]


def test_the_interval() -> None:
    assert api.put_pulse_interval(cluster_name="local", minutes=30).pulse_minutes == 30
    with pytest.raises(HTTPException) as refused:
        api.put_pulse_interval(cluster_name="local", minutes=1)
    assert refused.value.status_code == 422
    assert api.put_pulse_interval(cluster_name="local").pulse_minutes is None


def test_a_pulse_only_previews_until_changes_are_applied() -> None:
    (run,) = api.pulse_now(cluster_name="local")
    assert (run.catalog, run.outcome) == (CATALOG, RunOutcome.PREVIEWED)
    assert run.plan is not None
    assert run.plan == api.plan_catalog(cluster_name="local", catalog=CATALOG)
    assert not in_cluster(role=ALICE)
    api.put_apply_changes(cluster_name="local", apply=True)
    (run,) = api.pulse_now(cluster_name="local")
    assert (run.outcome, run.error) == (RunOutcome.APPLIED, None)
    assert in_cluster(role=ALICE)
    assert len(api.list_runs()) == 2
    latest, first = api.list_pulses(cluster="local")
    assert latest.id > first.id
    assert latest.finished_at is not None
    assert [each.id for each in api.list_runs(pulse=latest.id)] == [run.id]
    assert api.list_pulses(cluster="other") == []
    assert len(api.list_pulses(limit=1)) == 1


def test_a_dry_run_changes_nothing() -> None:
    result = api.dry_run_catalog(cluster_name="local", catalog=CATALOG)
    assert result.error is None
    assert not in_cluster(role=ALICE)
    assert api.list_runs() == []


def test_a_catalog_that_cannot_be_reached_is_recorded_and_the_next_goes_on() -> None:
    api.put_apply_changes(cluster_name="local", apply=True)
    with psycopg.connect() as connection:
        connection.execute(
            "INSERT INTO zzz_store.catalog (cluster, name) VALUES ('local', 'absent')"
        )
    runs = {run.catalog: run for run in api.pulse_now(cluster_name="local")}
    assert runs["absent"].outcome is RunOutcome.FAILED
    assert "absent" in (runs["absent"].error or "")
    assert runs["absent"].plan is None
    assert runs[CATALOG].outcome is RunOutcome.APPLIED
    (pulse,) = api.list_pulses()
    assert pulse.finished_at is not None


def test_a_declaration_that_breaks_a_rule_is_recorded_as_failed() -> None:
    with psycopg.connect() as connection:
        connection.execute(
            "INSERT INTO zzz_store.role (cluster, name) VALUES ('local', 'wrong')"
        )
    (run,) = api.pulse_now(cluster_name="local")
    assert run.outcome is RunOutcome.FAILED
    (pulse,) = api.list_pulses()
    assert pulse.finished_at is not None


def test_the_timer() -> None:
    check_timers()
    assert len(api.list_pulses()) == 1
    check_timers()
    assert len(api.list_pulses()) == 1, "it is not due yet"
    with psycopg.connect() as connection:
        connection.execute(
            "UPDATE zzz_store.pulse SET started_at = %s",
            (datetime.now(UTC) - timedelta(minutes=11),),
        )
    check_timers()
    assert len(api.list_pulses()) == 2
    api.put_pulse_interval(cluster_name="local")
    with psycopg.connect() as connection:
        connection.execute("DELETE FROM zzz_store.pulse")
    check_timers()
    assert api.list_pulses() == [], "its timer is off"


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
    assert (added.apply_changes, added.pulse_minutes) == (False, 10)
    assert local.name == "local"
    assert [pulse.cluster for pulse in api.list_pulses()] == ["new"], (
        "local is not in the file"
    )
    (run,) = api.list_runs()
    assert (run.catalog, run.outcome) == ("postgres", RunOutcome.PREVIEWED)
    with pytest.raises(HTTPException) as refused:
        api.plan_catalog(cluster_name="local", catalog=CATALOG)
    assert refused.value.status_code == 409


def test_a_cluster_of_the_file_that_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.put_apply_changes(cluster_name="local", apply=True)
    write_clusters_file(
        folder=tmp_path,
        monkeypatch=monkeypatch,
        lines=("local = host=127.0.0.1 port=1",),
    )
    check_timers()
    (local,) = api.list_clusters()
    assert (local.port, local.apply_changes) == (1, True)
    (run,) = api.list_runs()
    assert run.outcome is RunOutcome.FAILED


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
            store.save_declaration(declaration=other)


def test_a_block_that_raises_saves_nothing() -> None:
    with pytest.raises(RuntimeError):
        with Store.connect(config=Config()) as store:
            store.set_apply_changes(cluster="local", apply=True)
            raise RuntimeError
    (local,) = api.list_clusters()
    assert local.apply_changes is False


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


def test_a_pulse_of_a_cluster_that_is_not_in_the_file_fails(
    port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_clusters_file(
        folder=tmp_path,
        monkeypatch=monkeypatch,
        lines=(f"other = host=127.0.0.1 port={port}",),
    )
    (run,) = api.pulse_now(cluster_name="local")
    assert (run.catalog, run.outcome, run.plan) == (CATALOG, RunOutcome.FAILED, None)
    assert run.error == "cluster 'local' is not in the clusters file"
    (pulse,) = api.list_pulses()
    assert pulse.finished_at is not None


def test_a_pulse_with_a_file_that_cannot_be_read_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RK_CLUSTERS_FILE", "/absent/clusters")
    (run,) = api.pulse_now(cluster_name="local")
    assert run.outcome is RunOutcome.FAILED
    assert "/absent/clusters" in (run.error or "")
    with pytest.raises(HTTPException) as refused:
        api.plan_catalog(cluster_name="local", catalog=CATALOG)
    assert refused.value.status_code == 409
