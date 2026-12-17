from __future__ import annotations
from dataclasses import dataclass
import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from pydantic import TypeAdapter
from shared.platform import Platform
from shared.postgres.role import Role

_ROLE = TypeAdapter(Role)
_ROLES = TypeAdapter(list[Role])
_PLATFORM = TypeAdapter(Platform)


class RolekeeperError(Exception):
    """status is the one to answer the browser with."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _message(body: bytes, status: int) -> str:
    """FastAPI's detail is a text, or a list with one entry per field that is not
    valid."""
    try:
        detail = json.loads(body)["detail"]
        if isinstance(detail, list):
            return "; ".join(str(each["msg"]) for each in detail)
        return str(detail)
    except (ValueError, KeyError, TypeError):
        return f"rolekeeper answered with status {status}"


@dataclass(frozen=True)
class Rolekeeper:
    """Rolekeeper's API, as far as the GUI uses it."""

    url: str  # without a slash at the end

    def platform(self) -> Platform:
        return _PLATFORM.validate_json(self._call(method="GET", path="/platform"))

    def roles(self, cluster: str) -> list[Role]:
        return _ROLES.validate_json(
            self._call(method="GET", path=self._roles(cluster=cluster))
        )

    def save_role(self, cluster: str, role: Role) -> Role:
        path = f"{self._roles(cluster=cluster)}/{quote(role.name, safe='')}"
        return _ROLE.validate_json(
            self._call(method="PUT", path=path, body=_ROLE.dump_json(role))
        )

    def save_roles(self, cluster: str, roles: list[Role]) -> None:
        """All of them, or none."""
        self._call(
            method="PUT",
            path=self._roles(cluster=cluster),
            body=_ROLES.dump_json(roles),
        )

    def delete_role(self, cluster: str, name: str) -> None:
        self._call(
            method="DELETE",
            path=f"{self._roles(cluster=cluster)}/{quote(name, safe='')}",
        )

    @staticmethod
    def _roles(cluster: str) -> str:
        return f"/clusters/{quote(cluster, safe='')}/roles"

    def _call(self, method: str, path: str, body: bytes | None = None) -> bytes:
        request = Request(
            self.url + path,
            data=body,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=30) as response:
                return response.read()
        except HTTPError as error:
            status = error.code if error.code < 500 else 502
            raise RolekeeperError(
                status=status, message=_message(body=error.read(), status=error.code)
            ) from error
        except (URLError, TimeoutError, ConnectionError) as error:
            raise RolekeeperError(
                status=502, message="rolekeeper's API cannot be reached"
            ) from error
