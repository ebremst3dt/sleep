from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import logging
from pathlib import Path
import re
from zoneinfo import ZoneInfo
from plenv import (
    env_var,
    env_var_bool,
    env_var_int,
    env_var_path,
    env_var_tz,
    env_var_url,
)
from gui.server.snapshots import SnapshotSettings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Oidc:
    """The Keycloak realm that people log in with, and who of them may do what."""

    issuer: str  # the realm as the browser reaches it
    client_id: str  # the public client the browser logs in with
    audience: str  # the aud that a token must carry
    id_claim: str  # the claim of a token that says who it is, such as their HSA-ID
    admins_file: Path  # the secret file that lists the admins: see gui.server.login
    # The Keycloak role that may use the app. None = everyone who can log in.
    reader_role: str | None
    # Where the signing keys are. None = the issuer's discovery document says.
    jwks_url: str | None

    @classmethod
    def from_environment(cls, issuer: str) -> Oidc:
        client_id = env_var("POME_OIDC_CLIENT_ID", required=True)
        return cls(
            issuer=issuer,
            client_id=client_id,
            audience=env_var("POME_OIDC_AUDIENCE", default=client_id, required=True),
            id_claim=env_var(
                "POME_OIDC_ID_CLAIM", default="preferred_username", required=True
            ),
            admins_file=env_var_path("POME_ADMINS_FILE", required=True),
            reader_role=env_var("POME_OIDC_READER_ROLE", should_print_unset=False),
            jwks_url=env_var_url("POME_OIDC_JWKS_URL", should_print_unset=False),
        )


def _read_days(file: Path) -> int | None:
    """None = there is no number from 1 to 3650 in the file, and the log says so."""
    try:
        text = file.read_text().strip()
    except (OSError, UnicodeDecodeError) as error:
        logger.error("cannot read how long access can last: %s", error)
        return None
    if not re.fullmatch(r"[0-9]{1,4}", text) or not 1 <= int(text) <= 3650:
        logger.error("how long access can last must be a number from 1 to 3650")
        return None
    return int(text)


def _longest_access_days(file: Path | None) -> int:
    """At the start, where what is not right is an error."""
    days = env_var_int("POME_LONGEST_ACCESS_DAYS", should_print_unset=False)
    if file is None:
        return 730 if days is None else days
    if days is not None:
        raise ValueError(
            "set POME_LONGEST_ACCESS_DAYS or POME_LONGEST_ACCESS_DAYS_FILE, not both"
        )
    in_file = _read_days(file=file)
    if in_file is None:
        raise ValueError(
            "the file of POME_LONGEST_ACCESS_DAYS_FILE must have a number from 1 to 3650"
        )
    return in_file


@dataclass(frozen=True)
class Settings:
    """The settings of the GUI, from its environment variables."""

    rolekeeper_url: str  # where rolekeeper's API is reached
    static_dir: Path  # the built web app
    schema: str  # the schema of the GUI's own tables: see gui.server.requests
    # Where a day starts and ends in Pome notation: see gui.server.pome_notation.
    zone: ZoneInfo
    snapshots: SnapshotSettings
    # Whoever does nothing in the app for this long is logged out. POME_IDLE_MINUTES,
    # or 30.
    idle_minutes: int
    # How many days ahead access can end, at most. POME_LONGEST_ACCESS_DAYS, or
    # 730: two years.
    longest_access_days: int
    # Has the number in it instead, so that it can be changed without a restart.
    # POME_LONGEST_ACCESS_DAYS_FILE, or None.
    longest_access_days_file: Path | None
    # Says yes or no: whether the app can let a role create catalogs. None = yes.
    create_catalogs_file: Path | None
    oidc: Oidc | None  # None = dev login: anyone is whichever user they choose

    def __post_init__(self) -> None:
        if not 1 <= self.idle_minutes <= 1440:
            raise ValueError(
                f"idle_minutes must be from 1 to 1440, not {self.idle_minutes}"
            )
        if not 1 <= self.longest_access_days <= 3650:
            raise ValueError(
                "longest_access_days must be from 1 to 3650, "
                f"not {self.longest_access_days}"
            )

    def latest_end(self, now: datetime) -> datetime:
        """When the last day that access can have is over, in the time zone. The file is
        read again each time. While it is not right, what it said at the start is used."""
        days = self.longest_access_days
        if self.longest_access_days_file is not None:
            days = _read_days(file=self.longest_access_days_file) or days
        last_day = now.astimezone(self.zone) + timedelta(days=days)
        return datetime.combine(last_day + timedelta(days=1), time(), self.zone)

    def catalogs_allowed(self) -> bool:
        """Whether the app can let a role create catalogs: CREATEDB. The file is read
        again each time, so that it can be turned off without a restart. No while it
        cannot be read or understood."""
        if self.create_catalogs_file is None:
            return True
        try:
            answer = self.create_catalogs_file.read_text().strip().lower()
        except (OSError, UnicodeDecodeError) as error:
            logger.error("nobody may create catalogs, cannot read the file: %s", error)
            return False
        if answer not in ("yes", "true", "no", "false"):
            logger.error("nobody may create catalogs, the file must say yes or no")
        return answer in ("yes", "true")

    @classmethod
    def from_environment(cls) -> Settings:
        """Raises unless exactly one way to log in is chosen, so that a forgotten
        setting never leaves the GUI open."""
        dev_login = env_var_bool("POME_DEV_LOGIN", default=False)
        issuer = env_var_url("POME_OIDC_ISSUER", should_print_unset=False)
        if bool(dev_login) == bool(issuer):
            raise ValueError(
                "set either POME_OIDC_ISSUER, or POME_DEV_LOGIN=true when "
                "working locally, and not both"
            )
        days_file = env_var_path(
            "POME_LONGEST_ACCESS_DAYS_FILE", should_print_unset=False
        )
        built = Path(__file__).resolve().parent.parent / "web" / "dist"
        return cls(
            rolekeeper_url=env_var_url(
                "POME_ROLEKEEPER_URL", default="http://127.0.0.1:8000", required=True
            ).rstrip("/"),
            static_dir=env_var_path("POME_STATIC_DIR", default=built, required=True),
            schema=env_var("POME_SCHEMA", default="zzz_gui", required=True),
            zone=ZoneInfo(
                env_var_tz("POME_TIME_ZONE", default="Europe/Stockholm", required=True)
            ),
            snapshots=SnapshotSettings(
                hours=env_var_int("POME_SNAPSHOT_HOURS", default=1, required=True),
                days=env_var_int("POME_SNAPSHOT_DAYS", default=30, required=True),
                most=env_var_int("POME_SNAPSHOT_MOST", default=168, required=True),
            ),
            idle_minutes=env_var_int("POME_IDLE_MINUTES", default=30, required=True),
            longest_access_days=_longest_access_days(file=days_file),
            longest_access_days_file=days_file,
            create_catalogs_file=env_var_path(
                "POME_CREATE_CATALOGS_FILE", should_print_unset=False
            ),
            oidc=Oidc.from_environment(issuer=issuer.rstrip("/")) if issuer else None,
        )
