"""A PostgreSQL of its own for these tests, on a free port. Nothing that runs already is
used. Without PostgreSQL's own programs on the PATH the tests are skipped."""

from __future__ import annotations
from collections.abc import Generator
import os
from pathlib import Path
import shutil
import socket
import subprocess
import psycopg
from psycopg import sql
import pytest
from tests.browser.cluster import CATALOG, CONFIG, OTHER_CATALOG

STORE_CATALOG = "store"


def _free_port() -> int:
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return found.getsockname()[1]


@pytest.fixture(scope="session")
def postgres_port(tmp_path_factory: pytest.TempPathFactory) -> Generator[int]:
    pg_ctl, server = shutil.which("pg_ctl"), shutil.which("postgres")
    if pg_ctl is None or server is None:
        pytest.skip("needs pg_ctl and postgres on the PATH")
    folder: Path = tmp_path_factory.mktemp("postgres")
    data, port = folder / "data", _free_port()
    subprocess.run(
        [pg_ctl, "initdb", "-D", data, "-o", "-U postgres -A trust -E UTF8 --locale=C"],
        check=True,
        capture_output=True,
    )
    options = f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories=''"
    log = folder / "log"
    subprocess.run(
        [pg_ctl, "start", "-w", "-D", data, "-l", log, "-o", options],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    try:
        yield port
    finally:
        subprocess.run(
            [pg_ctl, "stop", "-D", data, "-m", "immediate"],
            check=True,
            capture_output=True,
        )


def _remove_all(port: int) -> None:
    """The catalogs and the roles of the test before."""
    dsn = f"host=127.0.0.1 port={port} user=postgres dbname=postgres"
    with psycopg.connect(dsn, autocommit=True) as connection:
        for catalog in (CATALOG, OTHER_CATALOG, STORE_CATALOG):
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(catalog)
                )
            )
        roles = connection.execute(
            "SELECT rolname FROM pg_roles WHERE rolname LIKE 'slp\\_%'"
        ).fetchall()
        for (role,) in roles:
            connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.fixture
def port(postgres_port: int, monkeypatch: pytest.MonkeyPatch) -> int:
    """With empty catalogs, and with the environment that the API is started with."""
    for variable in os.environ:
        if variable.startswith(("RK_", "PG")):
            monkeypatch.delenv(variable)
    _remove_all(port=postgres_port)
    dsn = f"host=127.0.0.1 port={postgres_port} user=postgres dbname=postgres"
    with psycopg.connect(dsn, autocommit=True) as connection:
        for catalog in (CATALOG, STORE_CATALOG):
            connection.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(catalog))
            )
    monkeypatch.setenv("PGHOST", "127.0.0.1")
    monkeypatch.setenv("PGPORT", str(postgres_port))
    monkeypatch.setenv("PGUSER", "postgres")
    monkeypatch.setenv("PGDATABASE", STORE_CATALOG)
    monkeypatch.setenv("RK_PLATFORM_NAME", CONFIG.platform_name)
    monkeypatch.setenv("RK_CREATE_SCHEMAS", "true")
    return postgres_port
