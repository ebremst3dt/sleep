"""How a cluster is reached. No PostgreSQL is needed."""

from __future__ import annotations
import pytest
from postgres.cluster import Cluster


@pytest.mark.parametrize(
    ("uri", "host", "port"),
    [
        ("postgresql://keeper:secret@db.example.com:5433", "db.example.com", 5433),
        ("host=db.example.com user=keeper password=secret", "db.example.com", 5432),
    ],
)
def test_the_host_and_port_come_from_the_uri(uri: str, host: str, port: int) -> None:
    cluster = Cluster(name="main", uri=uri)
    assert (cluster.host, cluster.port) == (host, port)
    assert "secret" not in repr(cluster)


@pytest.mark.parametrize(
    "uri",
    [
        "user=keeper password=secret",
        "host=a,b port=1,2 password=secret",
        "secret is not a URI",
    ],
)
def test_a_wrong_uri_is_refused_without_showing_it(uri: str) -> None:
    with pytest.raises(ValueError, match="one host and one port") as refused:
        Cluster(name="main", uri=uri)
    assert "secret" not in str(refused.value)
