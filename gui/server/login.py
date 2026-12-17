from __future__ import annotations
from dataclasses import dataclass
from functools import lru_cache
import json
import logging
from pathlib import Path
import urllib.request
import jwt
from gui.server.settings import Oidc

logger = logging.getLogger(__name__)

_ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "ES256", "ES384"]


@dataclass(frozen=True)
class User:
    """A person who uses the GUI. Not a role in any cluster."""

    id: str  # the HSA-ID, or the key of a dev user
    name: str  # shown in the GUI
    # Saves roles directly and decides requests. Everyone else asks with a request.
    admin: bool


# Who the dev login can act as. The first is the default.
DEV_USERS = (
    User(id="ada", name="Ada Admin", admin=True),
    User(id="ulla", name="Ulla User", admin=False),
    User(id="uno", name="Uno User", admin=False),
)


@dataclass(frozen=True)
class Login:
    """A verified token, or a dev user."""

    user: User
    # The Keycloak session that the token is from: the same until they log in again.
    # With the dev login the browser makes it up. None = it is not known.
    session: str | None


class LoginError(Exception):
    """status is 401 when logging in again could help, and 403 when it could not."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def dev_login(user_id: str | None, session: str | None) -> Login:
    user = next((user for user in DEV_USERS if user.id == user_id), DEV_USERS[0])
    return Login(user=user, session=session)


@lru_cache
def key_client(oidc: Oidc) -> jwt.PyJWKClient:
    """Kept between requests: it caches the keys, and fetches them again when a token
    is signed with one it does not know."""
    url = oidc.jwks_url
    if url is None:
        discovery = f"{oidc.issuer}/.well-known/openid-configuration"
        with urllib.request.urlopen(discovery, timeout=10) as response:
            url = str(json.load(response)["jwks_uri"])
    return jwt.PyJWKClient(url)


def token_login(
    oidc: Oidc, authorization: str | None, ended_too: bool = False
) -> Login:
    """Who the Authorization header says is asking, once its token is verified. With
    ended_too, a token that has run out will do: only for what gives no access."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise LoginError(status=401, message="log in first")
    try:
        claims = jwt.decode(
            token,
            key_client(oidc).get_signing_key_from_jwt(token).key,
            algorithms=_ALGORITHMS,
            audience=oidc.audience,
            issuer=oidc.issuer,
            options={"require": ["exp", "iss", "aud"], "verify_exp": not ended_too},
        )
    except jwt.PyJWKClientConnectionError as error:
        raise LoginError(
            status=503, message="the login server cannot be reached"
        ) from error
    except jwt.PyJWTError as error:
        logger.info("refused a token: %s", error)
        raise LoginError(status=401, message="the login is no longer valid") from error
    except OSError as error:
        raise LoginError(
            status=503, message="the login server cannot be reached"
        ) from error
    if oidc.reader_role is not None and oidc.reader_role not in _keycloak_roles(
        claims=claims, client_id=oidc.client_id
    ):
        raise LoginError(status=403, message="your account has no access to this app")
    user_id = normal_id(written=str(claims.get(oidc.id_claim) or ""))
    if not user_id:
        raise LoginError(
            status=403,
            message=f"the login does not say who you are: no {oidc.id_claim}",
        )
    name = str(claims.get("name") or user_id)
    user = User(
        id=user_id, name=name, admin=user_id in read_admins(file=oidc.admins_file)
    )
    session = claims.get("sid")
    return Login(user=user, session=str(session) if session else None)


def normal_id(written: str) -> str:
    """An HSA-ID is written in upper and in lower case."""
    return written.strip().lower()


def read_admins(file: Path) -> frozenset[str]:
    """One HSA-ID per line, or several with commas between them. What follows a # is a
    comment.

    Read again for each request, so that someone who is taken off the list is no
    longer an admin, without a restart. Nobody is an admin while it cannot be read.
    """
    try:
        lines = file.read_text().splitlines()
    except (OSError, UnicodeDecodeError) as error:
        logger.error("nobody is an admin, the list cannot be read: %s", error)
        return frozenset()
    written = ",".join(line.partition("#")[0] for line in lines).split(",")
    return frozenset(normal_id(written=each) for each in written) - {""}


def _keycloak_roles(claims: dict[str, object], client_id: str) -> frozenset[str]:
    """The realm's roles, and those of the GUI's own client."""
    resources = claims.get("resource_access")
    client = resources.get(client_id) if isinstance(resources, dict) else None
    found: set[str] = set()
    for holder in (claims.get("realm_access"), client):
        roles = holder.get("roles") if isinstance(holder, dict) else None
        if isinstance(roles, list):
            found.update(str(role) for role in roles)
    return frozenset(found)
