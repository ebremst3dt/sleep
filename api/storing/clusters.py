"""Which clusters there are and how each is reached: from the file that
config.clusters_file names, or without one from the store. The file holds passwords, so
nothing raised or logged here has a URI in it."""

from __future__ import annotations
from pathlib import Path
from api.cluster import Cluster
from api.storing.store import Store
from shared.validation import LONGEST_CLUSTER, require_name_part, require_unique_names


def read_clusters_file(file: Path) -> tuple[Cluster, ...]:
    """One cluster per line, as its name, an equals sign and its URI. A line that
    starts with # is a comment.

    Raises OSError when the file cannot be read, and ValueError for a line that is not
    right."""
    listed: list[Cluster] = []
    for number, line in enumerate(file.read_text().splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, _, uri = (part.strip() for part in line.partition("="))
        if not uri:
            raise ValueError(f"line {number} of the clusters file is not name = URI")
        # Not with the name in the message: it can be part of a URI without a name.
        try:
            require_name_part(kind="cluster name", part=name, longest=LONGEST_CLUSTER)
        except ValueError:
            raise ValueError(
                f"line {number} of the clusters file must start with a name of only "
                f"lowercase letters and digits, at most {LONGEST_CLUSTER}"
            ) from None
        listed.append(Cluster(name=name, uri=uri))
    require_unique_names(kind="cluster", names=(cluster.name for cluster in listed))
    return tuple(listed)


def get_clusters(store: Store) -> tuple[Cluster, ...]:
    """The clusters of the file, which is read each time, so that a change to it counts
    at once. Without a file, those in the store, at the host and port stored for them.

    Raises what read_clusters_file does."""
    if store.config.clusters_file is not None:
        return read_clusters_file(file=Path(store.config.clusters_file))
    return tuple(
        Cluster.at(name=each.name, host=each.host, port=each.port)
        for each in store.all_settings()
    )


def get_cluster(store: Store, name: str) -> Cluster:
    """Raises what read_clusters_file does, and LookupError for a cluster that is not in
    the file: whoever took it out does not want it to be connected to."""
    for cluster in get_clusters(store=store):
        if cluster.name == name:
            return cluster
    raise LookupError(f"cluster {name!r} is not in the clusters file")
