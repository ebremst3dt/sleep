"""The web app and the login in front of rolekeeper's API. Start it with:
uvicorn gui.server.app:app --port 8100

rolekeeper's API has no login of its own, so it must only be reachable from here.
"""

from __future__ import annotations
import asyncio
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import logging
from operator import attrgetter
from typing import Annotated
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
import psycopg
from starlette.middleware.base import RequestResponseEndpoint
from gui.server.audit import (
    ApprovalFailed,
    AuditDownloaded,
    AuditEvent,
    AuditFilter,
    AuditLog,
    AuditPage,
    FirstSignedIn,
    GrantersChanged,
    PersonTied,
    RequestApproved,
    RequestRejected,
    RequestSubmitted,
    RequestWithdrawn,
    RoleChanged,
    RoleCreated,
    RoleDeleted,
    RolesImported,
    SignedIn,
    SignedOut,
    SnapshotDownloaded,
    SnapshotRestored,
    SnapshotTaken,
    as_csv,
)
from gui.server.granters import Granter, GranterTables, Granting, granting
from gui.server.login import (
    DEV_USERS,
    Login,
    LoginError,
    User,
    dev_login,
    token_login,
)
from gui.server.people import OwnRole, PeopleTables, Person
from gui.server.pome_notation.cart import CartChanges, find_cart_changes
from gui.server.pome_notation.changes import (
    Changes,
    Difference,
    find_changes,
)
from gui.server.pome_notation.cluster import ClusterChange, ClusterRoles
from gui.server.pome_notation.parse import NotationProblem, PomeNotationParser
from gui.server.pome_notation.platform import PomePlatform
from gui.server.pome_notation.writing import write_pome
from gui.server.requests import (
    Change,
    ChangeKind,
    ChangeStatus,
    RequestTables,
    RoleRequest,
    clusters_of,
)
from gui.server.reviews import (
    CATALOGS_NOT_ALLOWED,
    UNDECIDED,
    ChangeError,
    RoleRules,
    changed_roles,
    keep_fixed_attributes,
    late_end_problem,
    with_impossible,
)
from gui.server.rolekeeper import Rolekeeper, RolekeeperError
from gui.server.settings import Settings
from gui.server.snapshots import Snapshot, SnapshotSettings, SnapshotTables
from shared.platform import PlatformName, ClusterSettings
from shared.postgres.role import Role, RoleName
from shared.role_names import RoleNameConfig, RoleNames
from shared.schema_roles import without_end

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

SETTINGS = Settings.from_environment()
ROLEKEEPER = Rolekeeper(url=SETTINGS.rolekeeper_url)


@contextmanager
def _tables(platform: PlatformName) -> Generator[RequestTables]:
    """Commits at the end, or rolls back when something is raised."""
    with psycopg.connect() as connection:
        yield RequestTables(
            connection=connection, schema=SETTINGS.schema, platform=platform
        )


def _audit(tables: RequestTables) -> AuditLog:
    """In the same transaction, so there is never one without the other."""
    return AuditLog(
        connection=tables.connection, schema=tables.schema, platform=tables.platform
    )


def _people(tables: RequestTables) -> PeopleTables:
    return PeopleTables(
        connection=tables.connection, schema=tables.schema, platform=tables.platform
    )


def _granters(tables: RequestTables) -> GranterTables:
    return GranterTables(
        connection=tables.connection, schema=tables.schema, platform=tables.platform
    )


def _snapshots(tables: RequestTables) -> SnapshotTables:
    return SnapshotTables(
        connection=tables.connection,
        schema=tables.schema,
        platform=tables.platform,
        settings=SETTINGS.snapshots,
    )


@contextmanager
def _recorded(
    tables: RequestTables, user: User, cluster: str, event: AuditEvent
) -> Generator[None]:
    """Records the event together with a save in rolekeeper that is made inside. If it
    cannot be recorded, it is not saved. If rolekeeper does not answer, the save may have
    been made, so it is recorded as that."""
    _audit(tables=tables).record(user=user, cluster=cluster, event=event)
    try:
        yield
    except RolekeeperError as error:
        if error.status >= 500:
            with _tables(platform=tables.platform) as others:
                _audit(tables=others).record(
                    user=user, cluster=cluster, event=event, answered=False
                )
        raise


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncGenerator[None]:
    # The tables are the same for every platform, and rolekeeper may not have started yet.
    no_platform = PlatformName("")
    with _tables(platform=no_platform) as tables:
        tables.create()
        _people(tables=tables).create()
        _granters(tables=tables).create()
        _snapshots(tables=tables).create()
        _audit(tables=tables).create()
    snapshots = asyncio.create_task(_take_snapshots())
    yield
    snapshots.cancel()
    with suppress(asyncio.CancelledError):
        await snapshots


async def _take_snapshots() -> None:
    """One each time, when something has changed since the latest."""
    while True:
        try:
            if await asyncio.to_thread(_take_snapshot, None, False):
                logger.info("took a snapshot")
        except (RolekeeperError, psycopg.Error) as error:
            logger.error("no snapshot was taken: %s", error)
        await asyncio.sleep(SETTINGS.snapshots.hours * 3600)


def _take_snapshot(note: str | None, always: bool) -> bool:
    now = _pome_platform()
    with _tables(platform=now.name) as tables:
        return _snapshots(tables=tables).take(
            content=_as_text(platform=now), note=note, always=always
        )


def _pome_platform() -> PomePlatform:
    platform = ROLEKEEPER.platform()
    clusters = tuple(
        ClusterRoles(
            cluster=cluster.name, roles=tuple(ROLEKEEPER.roles(cluster=cluster.name))
        )
        for cluster in platform.clusters
    )
    with _tables(platform=platform.name) as tables:
        people = tuple(_people(tables=tables).people())
        granters = _granters(tables=tables).granters()
    return PomePlatform(
        name=platform.name, clusters=clusters, people=people, granters=granters
    )


def _as_text(platform: PomePlatform) -> str:
    return write_pome(now=platform, config=RoleNameConfig(), zone=SETTINGS.zone)


app = FastAPI(
    title="PomeGrant",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=_lifespan,
)


@app.middleware("http")
async def _ask_for_the_latest(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    """Otherwise a browser can keep showing the page from before a new version. The
    files in /assets get a new name when they change, so those may be kept."""
    response = await call_next(request)
    if not request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(LoginError)
@app.exception_handler(RolekeeperError)
def _refused(request: Request, error: LoginError | RolekeeperError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=error.status)


@app.exception_handler(ChangeError)
def _not_possible(request: Request, error: ChangeError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=409)


@app.exception_handler(psycopg.IntegrityError)
@app.exception_handler(psycopg.DataError)
def _not_a_change(request: Request, error: psycopg.Error) -> JSONResponse:
    """The tables check what a change of each kind has to say."""
    return JSONResponse({"detail": "the changes are not complete"}, status_code=422)


@app.exception_handler(psycopg.OperationalError)
def _no_tables(request: Request, error: psycopg.OperationalError) -> JSONResponse:
    logger.error("the requests cannot be reached: %s", error)
    return JSONResponse({"detail": "the requests cannot be reached"}, status_code=503)


def _login(
    authorization: Annotated[str | None, Header()] = None,
    x_dev_user: Annotated[str | None, Header()] = None,
    x_dev_session: Annotated[str | None, Header()] = None,
) -> Login:
    if SETTINGS.oidc is None:
        return dev_login(user_id=x_dev_user, session=x_dev_session)
    return token_login(oidc=SETTINGS.oidc, authorization=authorization)


def _ending_login(
    authorization: Annotated[str | None, Header()] = None,
    x_dev_user: Annotated[str | None, Header()] = None,
    x_dev_session: Annotated[str | None, Header()] = None,
) -> Login:
    """Also one that has run out, such as when the computer was asleep."""
    if SETTINGS.oidc is None:
        return dev_login(user_id=x_dev_user, session=x_dev_session)
    return token_login(oidc=SETTINGS.oidc, authorization=authorization, ended_too=True)


type AnyLogin = Annotated[Login, Depends(_login)]


def _user(login: AnyLogin) -> User:
    return login.user


type LoggedIn = Annotated[User, Depends(_user)]


def _platform_name(user: LoggedIn) -> PlatformName:
    """Asked of rolekeeper each time, so there is one place to set it."""
    return ROLEKEEPER.platform().name


type CurrentPlatform = Annotated[PlatformName, Depends(_platform_name)]


def _names(cluster: str) -> RoleNames:
    """The config is made each time, because the platform's short name can change."""
    return RoleNames(config=RoleNameConfig(), cluster=cluster)


def _rules(cluster: str) -> RoleRules:
    latest_end = SETTINGS.latest_end(now=datetime.now(UTC))
    return RoleRules(
        names=_names(cluster=cluster),
        create_catalogs=SETTINGS.catalogs_allowed(),
        latest_end=latest_end,
    )


def _require_admin(user: User, doing: str) -> None:
    if not user.admin:
        raise HTTPException(403, f"only an admin can {doing}")


@dataclass(frozen=True)
class GuiConfig:
    """What the browser needs to know before anyone is logged in."""

    issuer: str | None  # None = the dev login
    client_id: str | None
    dev_users: tuple[User, ...]  # who can be acted as; empty without the dev login
    # Whether a role can be allowed to create catalogs: CREATEDB.
    create_catalogs: bool
    # The browser logs out whoever does nothing for this long.
    idle_minutes: int
    latest_end: datetime  # for access that is given now: see Settings.latest_end


@app.get("/healthz")
def healthz() -> str:
    return "ok"


@app.get("/api/config")
def get_config() -> GuiConfig:
    oidc = SETTINGS.oidc
    return GuiConfig(
        issuer=oidc.issuer if oidc else None,
        client_id=oidc.client_id if oidc else None,
        dev_users=() if oidc else DEV_USERS,
        create_catalogs=SETTINGS.catalogs_allowed(),
        idle_minutes=SETTINGS.idle_minutes,
        latest_end=SETTINGS.latest_end(now=datetime.now(UTC)),
    )


@app.get("/api/me")
def get_me(user: LoggedIn) -> User:
    return user


@dataclass(frozen=True)
class ShownCluster:
    """A cluster and how its roles are named."""

    cluster: ClusterSettings
    # What every rolname in it starts with, such as slp_local_dev_. The app hides it.
    role_prefix: str


@dataclass(frozen=True)
class ShownPlatform:
    """The platform as the browser gets it."""

    name: str  # shared.platform.Platform.name
    clusters: tuple[ShownCluster, ...]


@app.get("/api/platform")
def get_platform(login: AnyLogin) -> ShownPlatform:
    """The first thing that the app asks for after a login, so that is recorded here,
    and the person is saved. Opening the app again in the same login is not a new one,
    when the token says which login it is from."""
    platform = ROLEKEEPER.platform()
    with _tables(platform=platform.name) as tables:
        people = _people(tables=tables)
        kind = SignedIn if people.has_logged_in(user=login.user) else FirstSignedIn
        if login.session is None or _audit(tables=tables).record(
            user=login.user, cluster=None, event=kind(session=login.session)
        ):
            people.remember(user=login.user)
    return ShownPlatform(
        name=platform.name,
        clusters=tuple(
            ShownCluster(
                cluster=cluster, role_prefix=_names(cluster=cluster.name).prefix
            )
            for cluster in platform.clusters
        ),
    )


@dataclass(frozen=True)
class SignOut:
    """Why someone is logged out."""

    idle: bool  # they did nothing for Settings.idle_minutes


@app.post("/api/sign-out", status_code=204)
def sign_out(login: Annotated[Login, Depends(_ending_login)], asked: SignOut) -> None:
    """Only records it. The browser forgets the login and ends it in Keycloak."""
    if login.session is None:
        return
    idle_minutes = SETTINGS.idle_minutes if asked.idle else None
    with _tables(platform=ROLEKEEPER.platform().name) as tables:
        _audit(tables=tables).record(
            user=login.user,
            cluster=None,
            event=SignedOut(session=login.session, idle_minutes=idle_minutes),
        )


@app.get(
    "/api/clusters/{cluster}/roles",
    response_model_exclude={"__all__": {"hashed_password"}},
)
def list_roles(cluster: str, user: LoggedIn) -> list[Role]:
    return ROLEKEEPER.roles(cluster=cluster)


@app.put(
    "/api/clusters/{cluster}/roles/{name}",
    response_model_exclude={"hashed_password"},
)
def put_role(
    cluster: str, name: str, role: Role, user: LoggedIn, platform: CurrentPlatform
) -> Role:
    _require_admin(user=user, doing="save a role without a request")
    if role.name != name:
        raise HTTPException(422, f"the role is named {role.name!r}, not {name!r}")
    with _tables(platform=platform) as tables:
        tables.lock_roles(cluster=cluster)
        declared = ROLEKEEPER.roles(cluster=cluster)
        if keep_fixed_attributes(edited=role, declared=declared) != role:
            raise HTTPException(
                403,
                "superuser, inherit, create_role, replication, bypass_rls and config "
                "cannot be changed in this app",
            )
        before = next((each for each in declared if each.name == name), None)
        # One that has it already keeps it.
        gets_it = role.create_catalog and not (before and before.create_catalog)
        if gets_it and not SETTINGS.catalogs_allowed():
            raise HTTPException(403, CATALOGS_NOT_ALLOWED)
        for parent in without_end(role=role):
            raise ChangeError(f"say until when {name} is to have {parent}")
        latest_end = SETTINGS.latest_end(now=datetime.now(UTC))
        for parent, until in role.member_until.items():
            if before is not None and before.member_until.get(parent) == until:
                continue  # it may be from when the limit was another
            problem = late_end_problem(until=until, latest_end=latest_end)
            if problem is not None:
                raise ChangeError(f"{parent} for {name}: {problem}")
        # A hash is refused by rolekeeper, and is never to be in the audit log.
        after = replace(role, hashed_password=None)
        event = (
            RoleCreated(role=after)
            if before is None
            else RoleChanged(before=before, after=after)
        )
        if before is not None and not event.details:
            return before  # it is already what is declared
        with _recorded(tables=tables, user=user, cluster=cluster, event=event):
            saved = ROLEKEEPER.save_role(cluster=cluster, role=role)
    logger.info("%s (%s) saved role %s in %s", user.name, user.id, name, cluster)
    return saved


@app.delete("/api/clusters/{cluster}/roles/{name}", status_code=204)
def delete_role(
    cluster: str, name: str, user: LoggedIn, platform: CurrentPlatform
) -> None:
    _require_admin(user=user, doing="delete a role")
    with _tables(platform=platform) as tables:
        tables.lock_roles(cluster=cluster)
        declared = ROLEKEEPER.roles(cluster=cluster)
        role = next((each for each in declared if each.name == name), None)
        if role is None:
            raise HTTPException(404, f"role {name!r} is not declared")
        members = tuple(each.name for each in declared if name in each.member_of)
        _people(tables=tables).untie(own=OwnRole(cluster=cluster, role=role.name))
        _people(tables=tables).forget_unused()
        _granters(tables=tables).forget(cluster=cluster, role=role.name)
        with _recorded(
            tables=tables,
            user=user,
            cluster=cluster,
            event=RoleDeleted(role=role, members=members),
        ):
            ROLEKEEPER.delete_role(cluster=cluster, name=name)
    logger.info("%s (%s) deleted role %s in %s", user.name, user.id, name, cluster)


@dataclass(frozen=True)
class ShownGranters:
    """Who decides the members of which roles."""

    granters: tuple[Granter, ...]
    # The roles whose members the user decides now, as a granter.
    mine: tuple[RoleName, ...]


@app.get("/api/granters")
def list_granters(user: LoggedIn, platform: CurrentPlatform) -> ShownGranters:
    """Everyone sees them all, so that they know who to ask."""
    with _tables(platform=platform) as tables:
        granters = _granters(tables=tables).granters()
        theirs = _own_roles(tables=tables, user=user)
    mine: list[RoleName] = []
    for cluster in sorted({own.cluster for own in theirs}):
        may = granting(
            admin=user.admin,
            own=theirs,
            granters=granters,
            cluster=cluster,
            roles=_still_declared(cluster=cluster),
            now=datetime.now(UTC),
        )
        mine += sorted(may.granted)
    return ShownGranters(granters=granters, mine=tuple(mine))


def _own_roles(tables: RequestTables, user: User) -> tuple[OwnRole, ...]:
    people = _people(tables=tables).people()
    return next((each.roles for each in people if each.id == user.id), ())


def _granting(
    tables: RequestTables, user: User, cluster: str, roles: list[Role]
) -> Granting:
    return granting(
        admin=user.admin,
        own=_own_roles(tables=tables, user=user),
        granters=_granters(tables=tables).granters(),
        cluster=cluster,
        roles=roles,
        now=datetime.now(UTC),
    )


@dataclass(frozen=True)
class GranterUntil:
    """A granter of the role that is asked about."""

    granter: RoleName
    until: datetime


@app.put("/api/clusters/{cluster}/roles/{name}/granters", status_code=204)
def put_granters(
    cluster: str,
    name: str,
    granters: list[GranterUntil],
    user: LoggedIn,
    platform: CurrentPlatform,
) -> None:
    """These become the ones who decide the members of the role."""
    _require_admin(user=user, doing="decide who the granters are")
    if any(each.until.tzinfo is None for each in granters):
        raise HTTPException(422, "an end date must have a time zone")
    if len({each.granter for each in granters}) != len(granters):
        raise HTTPException(422, "a granter is there twice")
    with _tables(platform=platform) as tables:
        tables.lock_roles(cluster=cluster)
        declared = {role.name: role for role in ROLEKEEPER.roles(cluster=cluster)}
        role = declared.get(RoleName(name))
        if role is None:
            raise HTTPException(404, f"role {name!r} is not declared")
        for each in granters:
            granter = declared.get(each.granter)
            if granter is None or not granter.login:
                raise HTTPException(
                    409, f"{each.granter} is not a role that can log in"
                )
        before = tuple(
            each
            for each in _granters(tables=tables).granters()
            if (each.cluster, each.role) == (cluster, role.name)
        )
        after = tuple(
            Granter(
                cluster=cluster, granter=each.granter, role=role.name, until=each.until
            )
            for each in granters
        )
        latest_end = SETTINGS.latest_end(now=datetime.now(UTC))
        for each in after:
            problem = late_end_problem(until=each.until, latest_end=latest_end)
            if problem is not None and each not in before:
                raise ChangeError(f"{each.granter}: {problem}")
        event = GrantersChanged(role=role.name, before=before, after=after)
        if not event.details:
            return
        _granters(tables=tables).replace(before=before, after=after)
        _audit(tables=tables).record(user=user, cluster=cluster, event=event)
    logger.info(
        "%s (%s) changed the granters of %s in %s", user.name, user.id, name, cluster
    )


@dataclass(frozen=True)
class MemberUntil:
    """A membership that a granter gives."""

    until: datetime


@app.put("/api/clusters/{cluster}/roles/{name}/members/{member}", status_code=204)
def put_member(
    cluster: str,
    name: str,
    member: str,
    wanted: MemberUntil,
    user: LoggedIn,
    platform: CurrentPlatform,
) -> None:
    """Right away, without a request. A membership that is there gets the new end."""
    if wanted.until.tzinfo is None:
        raise HTTPException(422, "an end date must have a time zone")
    join = Change(
        kind=ChangeKind.JOIN,
        role=RoleName(member),
        parent=RoleName(name),
        until=wanted.until,
    )
    _change_member(platform=platform, cluster=cluster, change=join, user=user)


@app.delete("/api/clusters/{cluster}/roles/{name}/members/{member}", status_code=204)
def delete_member(
    cluster: str, name: str, member: str, user: LoggedIn, platform: CurrentPlatform
) -> None:
    leave = Change(kind=ChangeKind.LEAVE, role=RoleName(member), parent=RoleName(name))
    _change_member(platform=platform, cluster=cluster, change=leave, user=user)


def _change_member(
    platform: PlatformName, cluster: str, change: Change, user: User
) -> None:
    with _tables(platform=platform) as tables:
        tables.lock_roles(cluster=cluster)
        declared = ROLEKEEPER.roles(cluster=cluster)
        refusal = _granting(
            tables=tables, user=user, cluster=cluster, roles=declared
        ).refusal(change=change)
        if refusal is not None:
            raise HTTPException(403, refusal)
        steps = [change]
        if change.kind is ChangeKind.JOIN and any(
            role.name == change.role and change.parent in role.member_of
            for role in declared
        ):
            # It leaves first, so that the end can also become an earlier one.
            steps.append(replace(change, kind=ChangeKind.LEAVE, until=None))
        roles = changed_roles(
            rules=_rules(cluster=cluster),
            changes=steps,
            declared=declared,
            now=datetime.now(UTC),
        )
        for role in roles:
            before = next(each for each in declared if each.name == role.name)
            event = RoleChanged(
                before=before, after=replace(role, hashed_password=None)
            )
            if event.details:
                with _recorded(tables=tables, user=user, cluster=cluster, event=event):
                    ROLEKEEPER.save_role(cluster=cluster, role=role)
    logger.info(
        "%s (%s) changed %s as a member of %s in %s",
        *(user.name, user.id, change.role, change.parent, cluster),
    )


@app.get("/api/cart")
def get_cart(user: LoggedIn, platform: CurrentPlatform) -> tuple[Change, ...]:
    with _tables(platform=platform) as tables:
        return _cart(tables=tables, user=user)


def _cart(tables: RequestTables, user: User) -> tuple[Change, ...]:
    """With why a change must be altered before the cart can be submitted, if it must."""
    cart, now = tables.cart(user=user), datetime.now(UTC)
    for cluster in clusters_of(changes=cart):
        declared = _still_declared(cluster=cluster)
        cart = with_impossible(
            rules=_rules(cluster=cluster), changes=cart, declared=declared, now=now
        )
    return cart


@app.put("/api/clusters/{cluster}/cart/roles/{name}")
def put_in_cart(
    cluster: str,
    name: str,
    changes: list[Change],
    user: LoggedIn,
    platform: CurrentPlatform,
) -> tuple[Change, ...]:
    """What the cart has about the role becomes these changes. Returns the cart."""
    if any(change.role != name for change in changes):
        raise HTTPException(422, f"every change must be about {name!r}")
    if any(change.until and change.until.tzinfo is None for change in changes):
        raise HTTPException(422, "an end date must have a time zone")
    with _tables(platform=platform) as tables:
        tables.replace_in_cart(
            cluster=cluster, user=user, role=RoleName(name), changes=changes
        )
        cart = _cart(tables=tables, user=user)
        for change in cart:
            if (change.cluster, change.role) == (cluster, name) and change.impossible:
                raise ChangeError(change.impossible)
    return cart


@dataclass(frozen=True)
class NotationRequest:
    """What someone wants to ask for."""

    text: str  # in Pome notation

    def changes(self, cart: tuple[Change, ...]) -> CartChanges:
        """In every cluster. cart is what they have in it already."""
        parsed = PomeNotationParser(
            raw_notation_text=self.text, zone=SETTINGS.zone
        ).parse()
        changes: list[Change] = []
        problems = [*parsed.problems]
        stored = {each.name for each in ROLEKEEPER.platform().clusters}
        for cluster in parsed.clusters:
            if cluster.cluster not in stored:
                message = f"there is no cluster {cluster.cluster}"
                problems.append(NotationProblem(line=cluster.line, message=message))
                continue
            found = find_cart_changes(
                cluster=cluster,
                cart=cart,
                declared=ROLEKEEPER.roles(cluster=cluster.cluster),
                rules=_rules(cluster=cluster.cluster),
                now=datetime.now(UTC),
            )
            changes += found.changes
            problems += found.problems
        return CartChanges(
            changes=tuple(changes),
            problems=tuple(sorted(problems, key=attrgetter("line"))),
        )


@app.post("/api/cart/pome/check")
def check_pome_for_cart(
    wanted: NotationRequest, user: LoggedIn, platform: CurrentPlatform
) -> CartChanges:
    """What it would put in the cart. Changes nothing: it is asked while they type."""
    with _tables(platform=platform) as tables:
        cart = tables.cart(user=user)
    return wanted.changes(cart=cart)


@dataclass(frozen=True)
class AddedToCart:
    """With any problems, nothing was added."""

    cart: tuple[Change, ...]
    problems: tuple[NotationProblem, ...]


@app.post("/api/cart/pome")
def add_pome_to_cart(
    wanted: NotationRequest, user: LoggedIn, platform: CurrentPlatform
) -> AddedToCart:
    """Unlike in an import, what a role has and is not written stays."""
    with _tables(platform=platform) as tables:
        found = wanted.changes(cart=tables.cart(user=user))
        if not found.problems:
            tables.add_to_cart(user=user, changes=found.changes)
        return AddedToCart(
            cart=_cart(tables=tables, user=user), problems=found.problems
        )


@app.delete("/api/cart/{change_id}")
def remove_from_cart(
    change_id: int, user: LoggedIn, platform: CurrentPlatform
) -> tuple[Change, ...]:
    with _tables(platform=platform) as tables:
        tables.remove_from_cart(user=user, change_id=change_id)
        return _cart(tables=tables, user=user)


@dataclass(frozen=True)
class Words:
    """What someone writes when they submit a request."""

    title: str
    motivation: str


@app.post("/api/cart/submit", status_code=204)
def submit_cart(words: Words, user: LoggedIn, platform: CurrentPlatform) -> None:
    """The cart becomes one request, which can no longer be changed."""
    title, motivation = words.title.strip(), words.motivation.strip()
    if not title or not motivation:
        raise HTTPException(422, "a request needs a title and a motivation")
    with _tables(platform=platform) as tables:
        for change in _cart(tables=tables, user=user):
            if change.impossible:
                raise ChangeError(change.impossible)
        request = tables.submit_cart(user=user, title=title, motivation=motivation)
        if request is None:
            raise HTTPException(409, "the cart is empty")
        _audit(tables=tables).record(
            user=user,
            cluster=_where(request=request),
            event=RequestSubmitted(request=request),
        )
    logger.info("%s (%s) submitted request %d", user.name, user.id, request.id)


def _where(request: RoleRequest) -> str:
    """The clusters of a request, as the audit log has them."""
    return ", ".join(request.clusters)


@app.get("/api/requests")
def list_requests(user: LoggedIn, platform: CurrentPlatform) -> list[RoleRequest]:
    """Everyone's for an admin, and otherwise the user's own and the ones that have
    something for them to decide as a granter, or had."""
    with _tables(platform=platform) as tables:
        requests = tables.requests()
        theirs, granters = (
            _own_roles(tables=tables, user=user),
            _granters(tables=tables).granters(),
        )
    if not user.admin:
        own = {(each.cluster, each.role) for each in theirs}
        granted = {
            (each.cluster, each.role)
            for each in granters
            if (each.cluster, each.granter) in own
        }
        requests = [
            request
            for request in requests
            if request.person_id == user.id
            or any((each.cluster, each.parent) in granted for each in request.changes)
        ]
    undecided = [
        change
        for request in requests
        for change in request.changes
        if change.status in UNDECIDED
    ]
    now = datetime.now(UTC)
    for cluster in clusters_of(changes=undecided):
        rules, declared = _rules(cluster=cluster), _still_declared(cluster=cluster)
        may = granting(
            admin=user.admin,
            own=theirs,
            granters=granters,
            cluster=cluster,
            roles=declared,
            now=now,
        )
        requests = [
            _with_decidable(
                request=replace(
                    request,
                    changes=with_impossible(
                        rules=rules, changes=request.changes, declared=declared, now=now
                    ),
                ),
                cluster=cluster,
                may=may,
            )
            for request in requests
        ]
    return requests


def _with_decidable(request: RoleRequest, cluster: str, may: Granting) -> RoleRequest:
    changes = tuple(
        replace(change, decidable=may.refusal(change=change) is None)
        if change.cluster == cluster and change.status in UNDECIDED
        else change
        for change in request.changes
    )
    return replace(request, changes=changes)


def _still_declared(cluster: str) -> list[Role]:
    """None for a cluster that is no longer stored, so that a request for it does not
    hide the other requests."""
    try:
        return ROLEKEEPER.roles(cluster=cluster)
    except RolekeeperError as error:
        if error.status == 404:
            return []
        raise


@dataclass(frozen=True)
class Decision:
    """What an admin or a granter decides about some of the changes of a request, or all
    of them."""

    approve: bool  # False = reject
    change_ids: tuple[int, ...]
    note: str


@app.post("/api/requests/{request_id}/decision", status_code=204)
def decide(
    request_id: int, decision: Decision, user: LoggedIn, platform: CurrentPlatform
) -> None:
    """Approving saves the roles in rolekeeper. What was approved is written down before
    that, so that an interruption in between is seen: the changes are then left as
    approving, and can be approved again."""
    request = _start_decision(
        platform=platform, request_id=request_id, decision=decision, user=user
    )
    if decision.approve:
        _approve(
            platform=platform,
            request=request,
            note=decision.note.strip() or None,
            user=user,
        )


@dataclass(frozen=True)
class _ToSave:
    """What an approval does in one cluster."""

    cluster: str  # the store's name for it
    request: RoleRequest  # with only the changes in the cluster
    roles: list[Role]  # the ones that become different


def _approve(
    platform: PlatformName, request: RoleRequest, note: str | None, user: User
) -> None:
    """Nothing is saved unless the changes fit in every cluster. Then each cluster is
    saved by itself, all of its roles or none, because rolekeeper saves one at a time. At
    the first one that fails it stops, and what is already saved stays approved."""
    with _tables(platform=platform) as locks:
        for cluster in request.clusters:
            locks.lock_roles(cluster=cluster)
        try:
            parts = [
                _to_save(request=request, cluster=cluster)
                for cluster in request.clusters
            ]
        except ChangeError as error:
            _not_approved(platform=platform, request=request, why=str(error), user=user)
            raise
        for index, part in enumerate(parts):
            try:
                _save_approved(platform=platform, part=part, note=note, user=user)
            except RolekeeperError as error:
                unknown = error.status >= 500
                _not_approved(
                    platform=platform,
                    request=part.request,
                    why=str(error),
                    user=user,
                    unknown=unknown,
                )
                rest = request.within(
                    clusters=[each.cluster for each in parts[index + 1 :]]
                )
                if rest.changes:
                    reason = f"not tried, because {part.cluster} failed: {error}"
                    _not_approved(
                        platform=platform, request=rest, why=reason, user=user
                    )
                saved = [each.cluster for each in parts[:index]]
                raise _unfinished(
                    error=error, cluster=part.cluster, saved=saved
                ) from error


def _to_save(request: RoleRequest, cluster: str) -> _ToSave:
    part = request.within(clusters=(cluster,))
    try:
        declared = ROLEKEEPER.roles(cluster=cluster)
    except RolekeeperError as error:
        raise ChangeError(f"{error}, so nothing was saved") from error
    roles = changed_roles(
        rules=_rules(cluster=cluster),
        changes=part.changes,
        declared=declared,
        now=datetime.now(UTC),
    )
    return _ToSave(cluster=cluster, request=part, roles=roles)


def _save_approved(
    platform: PlatformName, part: _ToSave, note: str | None, user: User
) -> None:
    ids = [change.id for change in part.request.changes]
    with _tables(platform=platform) as tables:
        approved = RequestApproved(request=part.request, note=note)
        _audit(tables=tables).record(user=user, cluster=part.cluster, event=approved)
        tables.decide(
            change_ids=ids, status=ChangeStatus.APPROVED, user=user, note=note
        )
        if part.roles:
            ROLEKEEPER.save_roles(cluster=part.cluster, roles=part.roles)
    logger.info(
        "%s (%s) approved changes %s of request %d in %s",
        *(user.name, user.id, ids, part.request.id, part.cluster),
    )


def _not_approved(
    platform: PlatformName,
    request: RoleRequest,
    why: str,
    user: User,
    unknown: bool = False,
) -> None:
    """The changes wait again. When it is not known whether they were saved, they are
    left as approving instead."""
    with _tables(platform=platform) as tables:
        if not unknown:
            tables.undo_decision(change_ids=[change.id for change in request.changes])
        failed = ApprovalFailed(request=request, note=why)
        _audit(tables=tables).record(
            user=user,
            cluster=_where(request=request),
            event=failed,
            answered=not unknown,
        )


def _unfinished(
    error: RolekeeperError, cluster: str, saved: list[str]
) -> RolekeeperError:
    """What to tell the one who approved when the approval stopped at the cluster."""
    before = f" What is in {' and '.join(saved)} was saved." if saved else ""
    if error.status < 500:
        return RolekeeperError(
            status=error.status,
            message=f"nothing was saved in {cluster}: {error}.{before}",
        )
    return RolekeeperError(
        status=502,
        message=f"{error}, so it is not known whether the roles in {cluster} were saved."
        f"{before} Approve the changes again to finish.",
    )


def _start_decision(
    platform: PlatformName, request_id: int, decision: Decision, user: User
) -> RoleRequest:
    """The request, with only the changes that are decided."""
    with _tables(platform=platform) as tables:
        request = tables.lock_request(request_id=request_id)
        if request is None:
            raise HTTPException(404, f"there is no request {request_id}")
        chosen = set(decision.change_ids)
        changes = tuple(each for each in request.changes if each.id in chosen)
        if not changes or len(changes) != len(chosen):
            raise HTTPException(422, "choose changes of this request to decide")
        # One that was interrupted may have been saved, so it can only be approved.
        open_ = {ChangeStatus.PENDING}
        if decision.approve:
            open_.add(ChangeStatus.APPROVING)
        if any(change.status not in open_ for change in changes):
            raise HTTPException(409, "some of the changes are already decided")
        for cluster in () if user.admin else clusters_of(changes=changes):
            may = _granting(
                tables=tables,
                user=user,
                cluster=cluster,
                roles=_still_declared(cluster=cluster),
            )
            for change in changes:
                refusal = (
                    may.refusal(change=change) if change.cluster == cluster else None
                )
                if refusal is not None:
                    raise HTTPException(403, refusal)
        decided = replace(request, changes=changes)
        note = decision.note.strip() or None
        if decision.approve:
            tables.decide(
                change_ids=chosen, status=ChangeStatus.APPROVING, user=user, note=note
            )
            return decided
        tables.decide(
            change_ids=chosen, status=ChangeStatus.REJECTED, user=user, note=note
        )
        _audit(tables=tables).record(
            user=user,
            cluster=_where(request=decided),
            event=RequestRejected(request=decided, note=note),
        )
    logger.info(
        "%s (%s) rejected changes %s of request %d",
        *(user.name, user.id, sorted(chosen), request_id),
    )
    return decided


@dataclass(frozen=True)
class Withdrawal:
    """How someone takes back their own request."""

    to_cart: bool  # to alter it and submit it again. False = it is only taken back.


@app.post("/api/requests/{request_id}/withdraw", status_code=204)
def withdraw(
    request_id: int, wanted: Withdrawal, user: LoggedIn, platform: CurrentPlatform
) -> None:
    """What is decided already stays as it is."""
    with _tables(platform=platform) as tables:
        request = tables.lock_request(request_id=request_id)
        if request is None:
            raise HTTPException(404, f"there is no request {request_id}")
        if request.person_id != user.id:
            raise HTTPException(403, "only the one who asked can take back a request")
        if any(each.status is ChangeStatus.APPROVING for each in request.changes):
            raise HTTPException(
                409, "it is being approved, so it may be too late to take it back"
            )
        changes = tuple(
            each for each in request.changes if each.status is ChangeStatus.PENDING
        )
        if not changes:
            raise HTTPException(409, "everything in the request is already decided")
        ids = [change.id for change in changes]
        if wanted.to_cart:
            tables.copy_to_cart(user=user, change_ids=ids)
        tables.decide(
            change_ids=ids, status=ChangeStatus.WITHDRAWN, user=user, note=None
        )
        withdrawn = replace(request, changes=changes)
        _audit(tables=tables).record(
            user=user,
            cluster=_where(request=withdrawn),
            event=RequestWithdrawn(request=withdrawn, to_cart=wanted.to_cart),
        )
    logger.info("%s (%s) withdrew request %d", user.name, user.id, request_id)


@app.get("/api/people")
def list_people(user: LoggedIn, platform: CurrentPlatform) -> list[Person]:
    """Everyone who has logged in for an admin, and otherwise only the user."""
    with _tables(platform=platform) as tables:
        people = _people(tables=tables).people()
    return [person for person in people if user.admin or person.id == user.id]


@app.put("/api/people/{person_id}/roles", status_code=204)
def put_person_roles(
    person_id: str, roles: list[OwnRole], user: LoggedIn, platform: CurrentPlatform
) -> None:
    """These become the roles that are tied to the person."""
    _require_admin(user=user, doing="decide which roles are whose")
    with _tables(platform=platform) as tables:
        people = _people(tables=tables).people()
        person = next((each for each in people if each.id == person_id), None)
        if person is None:
            raise HTTPException(404, f"nobody with the id {person_id!r} has logged in")
        added = [own for own in roles if own not in person.roles]
        for cluster in sorted({own.cluster for own in added}):
            tables.lock_roles(cluster=cluster)
            can_log_in = {
                role.name for role in ROLEKEEPER.roles(cluster=cluster) if role.login
            }
            for own in added:
                if own.cluster == cluster and own.role not in can_log_in:
                    raise HTTPException(
                        409, f"{own.role} is not a role that can log in"
                    )
        for own in added:
            other = next((each for each in people if own in each.roles), None)
            if other is not None:
                raise HTTPException(409, f"{own.role} is already {other.name}'s")
        event = PersonTied(before=person, roles=tuple(roles))
        if not event.details:
            return
        _people(tables=tables).tie(person_id=person_id, roles=roles)
        _people(tables=tables).forget_unused()
        clusters = sorted({own.cluster for own in {*person.roles} ^ {*roles}})
        _audit(tables=tables).record(
            user=user, cluster=", ".join(clusters), event=event
        )
    logger.info("%s (%s) changed the roles of %s", user.name, user.id, person_id)


@dataclass(frozen=True)
class Snapshots:
    """What the admin page shows about snapshots."""

    snapshots: list[Snapshot]
    settings: SnapshotSettings


@app.get("/api/snapshots")
def list_snapshots(user: LoggedIn) -> Snapshots:
    _require_admin(user=user, doing="see the snapshots")
    now = _pome_platform()
    with _tables(platform=now.name) as tables:
        snapshots = _snapshots(tables=tables).snapshots(
            content_now=_as_text(platform=now)
        )
    return Snapshots(snapshots=snapshots, settings=SETTINGS.snapshots)


@app.post("/api/snapshots", status_code=204)
def take_snapshot(user: LoggedIn, platform: CurrentPlatform) -> None:
    _require_admin(user=user, doing="take a snapshot")
    _take_snapshot(note=f"by {user.name}", always=True)
    with _tables(platform=platform) as tables:
        _audit(tables=tables).record(user=user, cluster=None, event=SnapshotTaken())


@app.get("/api/pome")
def download_pome(
    user: LoggedIn,
    platform: CurrentPlatform,
    snapshot: int | None = None,
    cluster: str | None = None,
) -> PlainTextResponse:
    """In Pome notation: a snapshot, or what is declared now, in one cluster or all."""
    _require_admin(user=user, doing="download a snapshot")
    if snapshot is not None:
        with _tables(platform=platform) as tables:
            text, source = (
                _snapshot(tables=tables, snapshot_id=snapshot),
                f"snapshot {snapshot}",
            )
    else:
        now = _pome_platform()
        if cluster is not None:
            chosen = tuple(each for each in now.clusters if each.cluster == cluster)
            if not chosen:
                raise HTTPException(404, f"there is no cluster {cluster!r}")
            now = replace(now, clusters=chosen)
        text, source = _as_text(platform=now), "what is declared now"
    with _tables(platform=platform) as tables:
        _audit(tables=tables).record(
            user=user, cluster=cluster, event=SnapshotDownloaded(source=source)
        )
    return PlainTextResponse(text)


def _snapshot(tables: RequestTables, snapshot_id: int) -> str:
    content = _snapshots(tables=tables).content(snapshot_id=snapshot_id)
    if content is None:
        raise HTTPException(404, f"there is no snapshot {snapshot_id}")
    return content


@dataclass(frozen=True)
class Chosen:
    """What to import or restore. Exactly one of snapshot and text is given."""

    # False = an import: roles that are not in it are left alone. True = they are deleted.
    restore: bool
    snapshot: int | None = None  # Snapshot.id
    text: str | None = None  # in Pome notation

    def changes(self, now: PomePlatform) -> Changes:
        if (self.text is None) == (self.snapshot is None):
            raise HTTPException(422, "choose a snapshot or a text")
        text = self.text or ""
        if self.snapshot is not None:
            with _tables(platform=now.name) as tables:
                text = _snapshot(tables=tables, snapshot_id=self.snapshot)
        parsed = PomeNotationParser(raw_notation_text=text, zone=SETTINGS.zone).parse()
        return find_changes(
            parsed=parsed,
            now=now,
            restore=self.restore,
            create_catalogs=SETTINGS.catalogs_allowed(),
            latest_end=SETTINGS.latest_end(now=datetime.now(UTC)),
        )

    @property
    def source(self) -> str:
        return "a text" if self.snapshot is None else f"snapshot {self.snapshot}"


@app.post("/api/pome/compare")
def compare_pome(chosen: Chosen, user: LoggedIn) -> Difference:
    """What importing or restoring it would change. Changes nothing."""
    _require_admin(user=user, doing="import or restore")
    now = _pome_platform()
    return chosen.changes(now=now).difference(now=now)


@app.post("/api/pome/apply")
def apply_pome(chosen: Chosen, user: LoggedIn, platform: CurrentPlatform) -> list[str]:
    """Takes a snapshot first, so that it can be undone. Goes on with the rest when
    something cannot be saved, and returns what could not."""
    _require_admin(user=user, doing="import or restore")
    problems: list[str] = []
    with _tables(platform=platform) as locks:
        for cluster in sorted(each.name for each in ROLEKEEPER.platform().clusters):
            locks.lock_roles(cluster=cluster)
        now = _pome_platform()
        changes = chosen.changes(now=now)
        if changes.problems:
            first = changes.problems[0]
            raise HTTPException(422, f"line {first.line}: {first.message}")
        with _tables(platform=platform) as tables:
            doing = f"{chosen.source} was restored" if chosen.restore else "an import"
            _snapshots(tables=tables).take(
                content=_as_text(platform=now), note=f"before {doing}", always=True
            )
        failed: set[str] = set()
        for change in changes.clusters:
            try:
                problems += _apply_cluster(
                    platform=platform, change=change, now=now, chosen=chosen, user=user
                )
            except RolekeeperError as error:
                problems.append(f"{change.cluster} was not changed: {error}")
                failed.add(change.cluster)
        _apply_people(
            platform=platform,
            changes=changes.outside(clusters=failed),
            now=now,
            chosen=chosen,
            user=user,
        )
    doing = "restored" if chosen.restore else "imported"
    logger.info("%s (%s) %s %s", user.name, user.id, doing, chosen.source)
    return problems


def _applied(
    chosen: Chosen, lines: tuple[str, ...]
) -> SnapshotRestored | RolesImported:
    if chosen.restore:
        return SnapshotRestored(source=chosen.source, changes=lines)
    return RolesImported(changes=lines)


def _apply_cluster(
    platform: PlatformName,
    change: ClusterChange,
    now: PomePlatform,
    chosen: Chosen,
    user: User,
) -> list[str]:
    """Saves the roles, all of them or none, and then deletes the others one by one.
    Raises when nothing was saved, and otherwise returns what was not deleted."""
    cluster = change.cluster
    lines = tuple(
        f"{'new role ' if each.is_new else ''}{each.role}"
        + (f": {', '.join(each.lines)}" if each.lines else "")
        for each in change.difference(now=now.roles_in(cluster=cluster) or ()).saved
    )
    if change.saved:
        with _tables(platform=platform) as tables:
            event = _applied(chosen=chosen, lines=lines)
            with _recorded(tables=tables, user=user, cluster=cluster, event=event):
                ROLEKEEPER.save_roles(cluster=cluster, roles=[*change.saved])
    problems: list[str] = []
    for role in change.deleted:
        members = tuple(
            each.name
            for each in now.roles_in(cluster=cluster) or ()
            if role.name in each.member_of
        )
        try:
            with _tables(platform=platform) as tables:
                _people(tables=tables).untie(
                    own=OwnRole(cluster=cluster, role=role.name)
                )
                _granters(tables=tables).forget(cluster=cluster, role=role.name)
                event = RoleDeleted(role=role, members=members)
                with _recorded(tables=tables, user=user, cluster=cluster, event=event):
                    ROLEKEEPER.delete_role(cluster=cluster, name=role.name)
        except RolekeeperError as error:
            problems.append(f"{role.name} was not deleted: {error}")
    return problems


def _apply_people(
    platform: PlatformName,
    changes: Changes,
    now: PomePlatform,
    chosen: Chosen,
    user: User,
) -> None:
    """Whose the roles are, and who the granters are."""
    shown = changes.difference(now=now)
    lines = (
        *(f"{each.name} {', '.join(each.lines)}" for each in shown.people),
        *shown.granters,
    )
    if not lines:
        return
    with _tables(platform=platform) as tables:
        granters = changes.granters
        _granters(tables=tables).replace(before=granters.before, after=granters.after)
        people = _people(tables=tables)
        # All are untied before any is tied: a role can go from one to another.
        for change in changes.people:
            people.add(person=change.person)
            people.tie(person_id=change.person.id, roles=())
        for change in changes.people:
            people.tie(person_id=change.person.id, roles=change.roles)
        people.forget_unused()
        _audit(tables=tables).record(
            user=user, cluster=None, event=_applied(chosen=chosen, lines=lines)
        )


type ChosenEntries = Annotated[AuditFilter, Depends()]


@app.get("/api/audit")
def list_audit(
    chosen: ChosenEntries,
    user: LoggedIn,
    platform: CurrentPlatform,
    limit: Annotated[int, Query(ge=1, le=5000)] = 200,
) -> AuditPage:
    """The latest first, of every cluster. Everyone who can log in sees them."""
    with _tables(platform=platform) as tables:
        entries = _audit(tables=tables).entries(chosen=chosen, limit=limit + 1)
    return AuditPage(entries=entries[:limit], more=len(entries) > limit)


@app.get("/api/audit.csv")
def download_audit(
    chosen: ChosenEntries, user: LoggedIn, platform: CurrentPlatform
) -> Response:
    """All the chosen entries, the oldest first. Downloading is itself recorded."""
    with _tables(platform=platform) as tables:
        entries = _audit(tables=tables).entries(chosen=chosen, limit=None)
        _audit(tables=tables).record(
            user=user,
            cluster=None,
            event=AuditDownloaded(chosen=chosen, entries=len(entries)),
        )
    return Response(as_csv(entries=entries[::-1]), media_type="text/csv; charset=utf-8")


# Last: it answers every path that no route above does.
if SETTINGS.static_dir.is_dir():
    app.mount("/", StaticFiles(directory=SETTINGS.static_dir, html=True))
