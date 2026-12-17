"""The file that config.clusters_file names: which clusters there are, and how each is
reached. It holds passwords, so nothing raised or logged here has a DSN in it."""

from __future__ import annotations
from dataclasses import dataclass, field
import logging
from pathlib import Path
import psycopg
from psycopg.conninfo import conninfo_to_dict
from config import Config
from store.declaration import StoredCluster, in_schema, stored_clusters
from validation import LONGEST_CLUSTER, require_name_part, require_unique_names

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ListedCluster:
    """No PostgreSQL equivalent: one line of the file."""

    name: str  # the app's own name for the cluster
    host: str  # host in the connection string
    port: int  # port in the connection string
    dsn: str = field(repr=False)  # the connection string of libpq


def read_clusters(file: Path) -> tuple[ListedCluster, ...]:
    """One cluster per line, as its name, an equals sign and its DSN. A line that
    starts with # is a comment.

    Raises OSError when the file cannot be read, and ValueError for a line that is not
    right."""
    listed: list[ListedCluster] = []
    for number, line in enumerate(file.read_text().splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, _, dsn = (part.strip() for part in line.partition("="))
        if not dsn:
            raise ValueError(f"line {number} of the clusters file is not name = DSN")
        # Not with the name in the message: it can be part of a DSN without a name.
        try:
            require_name_part(kind="cluster name", part=name, longest=LONGEST_CLUSTER)
        except ValueError:
            raise ValueError(
                f"line {number} of the clusters file must start with a name of only "
                f"lowercase letters and digits, at most {LONGEST_CLUSTER}"
            ) from None
        try:
            parts = conninfo_to_dict(dsn)
            host, port = str(parts["host"]), int(parts.get("port") or 5432)
        except (psycopg.Error, KeyError, ValueError):
            raise ValueError(
                f"the DSN of cluster {name!r} must be a connection string with one "
                "host and one port"
            ) from None
        listed.append(ListedCluster(name=name, host=host, port=port, dsn=dsn))
    require_unique_names(kind="cluster", names=(cluster.name for cluster in listed))
    return tuple(listed)


def add_listed_clusters(store_connection: psycopg.Connection, config: Config) -> None:
    """Stores each cluster of the file that is not stored yet, with nothing declared
    and its changes not applied, and the host and port of those that have moved. One
    that is no longer in the file stays stored. Does not commit."""
    if config.clusters_file is None:
        return
    stored = {
        each.name: each
        for each in stored_clusters(store_connection=store_connection, config=config)
    }
    for listed in read_clusters(file=Path(config.clusters_file)):
        before = stored.get(listed.name)
        if before is not None and (before.host, before.port) == (
            listed.host,
            listed.port,
        ):
            continue
        saved = store_connection.execute(
            in_schema(
                config=config,
                query="""
                INSERT INTO {schema}.cluster AS cluster (
                    name, platform, host, port, pulse_minutes
                )
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (name) DO UPDATE
                    SET host = excluded.host, port = excluded.port
                    WHERE cluster.platform = excluded.platform
                """,
            ),
            (
                listed.name,
                config.platform_name,
                listed.host,
                listed.port,
                config.pulse_minutes or None,  # 0 = it starts with the timer off
            ),
        )
        if saved.rowcount == 0:
            logger.error("cluster %s is part of another platform", listed.name)
        elif before is None:
            logger.info("cluster %s was added from the clusters file", listed.name)


def is_listed(config: Config, cluster: str) -> bool:
    """Always, when there is no file."""
    if config.clusters_file is None:
        return True
    listed = read_clusters(file=Path(config.clusters_file))
    return any(each.name == cluster for each in listed)


def connect_to_cluster(
    config: Config, stored: StoredCluster, catalog: str
) -> psycopg.Connection:
    """With the DSN in the file, but to this catalog. Without a file, to the stored host
    and port. What neither says comes from the libpq environment variables.

    Raises LookupError for a cluster that is not in the file: whoever took it out does
    not want it to be connected to."""
    if config.clusters_file is None:
        return psycopg.connect(host=stored.host, port=stored.port, dbname=catalog)
    for listed in read_clusters(file=Path(config.clusters_file)):
        if listed.name == stored.name:
            return psycopg.connect(listed.dsn, dbname=catalog)
    raise LookupError(f"cluster {stored.name!r} is not in the clusters file")
