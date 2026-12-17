"""Starts PostgreSQL in Docker, rolekeeper and PomeGrant, for the tests and for the clips
in clips/, and takes them away again. Nothing that runs already is used."""

from __future__ import annotations
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import psycopg
from psycopg import sql
from pydantic import TypeAdapter
from api.cluster import Cluster
from api.storing.results import ReconcileClusterResult
from api.storing.store import Store
from shared.postgres.role import Role
from tests.browser.cluster import (
    CATALOG,
    CONFIG,
    OTHER_CATALOG,
    PIPELINE,
    SCHEMAS,
    InCluster,
    create_schemas,
    example_declaration,
)

ROOT = Path(__file__).parents[2]
BUILT = ROOT / "gui" / "web" / "dist"


@dataclass(frozen=True)
class Servers:
    rolekeeper: str  # the address of its API
    pomegrant: str
    cluster: InCluster

    def reconcile(self) -> None:
        """Does now what the timer does every few minutes."""
        url = f"{self.rolekeeper}/clusters/local/reconcile"
        body = _call(method="POST", url=url)
        result = TypeAdapter(ReconcileClusterResult).validate_python(body)
        for step in (result.roles, *result.catalogs, result.cleanup):
            assert step is not None
            assert (step.success, step.error) == (True, None)

    def declared_roles(self) -> list[Role]:
        """What the next reconcile starts from."""
        url = f"{self.rolekeeper}/clusters/local/roles"
        return TypeAdapter(list[Role]).validate_python(_call(method="GET", url=url))

    def declare(self, role: Role) -> None:
        """Without the app, for what it does not let anyone do."""
        _call(
            method="PUT",
            url=f"{self.rolekeeper}/clusters/local/roles/{role.name}",
            body=TypeAdapter(Role).dump_json(role),
        )


def _call(method: str, url: str, body: bytes | None = None) -> object:
    request = urllib.request.Request(
        url, method=method, data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def _free_port() -> int:
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return found.getsockname()[1]


@contextmanager
def _postgres() -> Generator[int]:
    """Its port."""
    port = _free_port()
    started = subprocess.run(
        [
            *("docker", "run", "--rm", "--detach", "--env", "POSTGRES_PASSWORD=test"),
            *("--publish", f"127.0.0.1:{port}:5432", "postgres:18"),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    try:
        yield port
    finally:
        container = started.stdout.strip()
        subprocess.run(["docker", "stop", container], check=True, capture_output=True)


def _connect_when_ready(dsn: str) -> psycopg.Connection:
    for _ in range(120):
        try:
            return psycopg.connect(dsn)
        except psycopg.OperationalError:
            time.sleep(0.5)
    raise TimeoutError("PostgreSQL did not start")


@contextmanager
def _server(app: str, path: str, log: Path, env: dict[str, str]) -> Generator[str]:
    """Its address, once it answers on the path."""
    port = _free_port()
    with log.open("w") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", app, "--port", str(port)],
            cwd=ROOT,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    address = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(address + path, timeout=5).close()
                break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.5)
        else:
            raise TimeoutError(f"{app} did not start:\n{log.read_text()}")
        yield address
    finally:
        process.terminate()
        process.wait()


@contextmanager
def running_servers(
    logs: Path, people: Mapping[str, tuple[str, ...]]
) -> Generator[Servers]:
    """people is who is declared in the cluster: see cluster.PEOPLE."""
    if not BUILT.exists():
        raise FileNotFoundError("build the web app first: npm run build in gui/web")
    # Without the settings of whoever starts them.
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("RK_", "POME_", "PG"))
    }
    with _postgres() as port:
        dsn = f"host=127.0.0.1 port={port} user=postgres password=test dbname=postgres"
        env |= {
            "PGHOST": "127.0.0.1",
            "PGPORT": str(port),
            "PGUSER": "postgres",
            "PGPASSWORD": "test",
            "PGDATABASE": "postgres",
            "RK_PLATFORM_NAME": CONFIG.platform_name,
            "RK_RECONCILE_MINUTES": "0",
        }
        with _connect_when_ready(dsn=dsn) as connection:
            store = Store(connection=connection, config=CONFIG)
            store.create_tables()
            store.track_clusters(clusters=[Cluster(name="local", uri=dsn)])
            store.save_cluster_declaration(
                cluster_declaration=example_declaration(people=people)
            )
        with psycopg.connect(dsn, autocommit=True) as connection:
            for catalog in (CATALOG, OTHER_CATALOG):
                connection.execute(
                    sql.SQL("CREATE DATABASE {}").format(sql.Identifier(catalog))
                )
        with _server(
            app="api.app:app", path="/platform", log=logs / "rolekeeper.log", env=env
        ) as rolekeeper:
            env |= {"POME_DEV_LOGIN": "true", "POME_ROLEKEEPER_URL": rolekeeper}
            with _server(
                app="gui.server.app:app",
                path="/healthz",
                log=logs / "pomegrant.log",
                env=env,
            ) as pomegrant:
                servers = Servers(
                    rolekeeper=rolekeeper,
                    pomegrant=pomegrant,
                    cluster=InCluster(dsn=dsn),
                )
                servers.reconcile()
                create_schemas(dsn=dsn)
                servers.reconcile()  # the grants on them
                _create_tables(dsn=dsn)
                yield servers


def _create_tables(dsn: str) -> None:
    """One in each schema, as the pipeline would."""
    with psycopg.connect(dsn, dbname=CATALOG) as connection:
        connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(PIPELINE)))
        for schema in SCHEMAS:
            table = sql.Identifier(schema, "item")
            connection.execute(sql.SQL("CREATE TABLE {} (id int)").format(table))
