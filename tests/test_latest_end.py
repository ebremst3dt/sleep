from __future__ import annotations
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import pytest
from api.config import Config
from gui.server.requests import Change, ChangeKind
from gui.server.reviews import ChangeError, RoleRules, changed_roles
from gui.server.settings import Settings
from gui.server.snapshots import SnapshotSettings
from shared.postgres.role import Role, RoleName
from shared.role_names import RoleNames


def settings(days: int, file: Path | None = None) -> Settings:
    return Settings(
        rolekeeper_url="",
        static_dir=Path(),
        schema="zzz_gui",
        zone=ZoneInfo("Europe/Stockholm"),
        snapshots=SnapshotSettings(hours=1, days=30, most=168),
        idle_minutes=30,
        longest_access_days=days,
        longest_access_days_file=file,
        create_catalogs_file=None,
        oidc=None,
    )


def test_the_last_day_is_included() -> None:
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    # 2026-12-17 is over.
    assert settings(days=1).latest_end(now=now) == datetime(
        2026, 12, 17, 23, tzinfo=UTC
    )


def test_the_day_is_the_one_in_the_time_zone() -> None:
    now = datetime(2026, 12, 16, 23, 30, tzinfo=UTC)  # 00:30 the day after in Stockholm
    assert settings(days=1).latest_end(now=now) == datetime(
        2026, 12, 18, 23, tzinfo=UTC
    )


def test_summer_time() -> None:
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    # 2027-06-30 is over, which is an hour earlier in UTC in the summer.
    assert settings(days=196).latest_end(now=now) == datetime(
        2027, 6, 30, 22, tzinfo=UTC
    )


@pytest.mark.parametrize("days", [0, -1, 3651])
def test_days_that_cannot_be_set(days: int) -> None:
    with pytest.raises(ValueError, match="longest_access_days"):
        settings(days=days)


def test_a_request_cannot_ask_for_longer() -> None:
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    latest_end = settings(days=30).latest_end(now=now)
    rules = RoleRules(
        names=RoleNames(config=Config(), cluster="local"),
        create_catalogs=True,
        latest_end=latest_end,
    )
    alice, team = Role(name=RoleName("alice"), login=True), Role(name=RoleName("team"))
    join = Change(
        kind=ChangeKind.JOIN, role=alice.name, parent=team.name, until=latest_end
    )
    (saved,) = changed_roles(
        rules=rules, changes=[join], declared=[alice, team], now=now
    )
    assert saved.member_until == {team.name: latest_end}
    late = Change(
        kind=ChangeKind.JOIN,
        role=alice.name,
        parent=team.name,
        until=latest_end + timedelta(seconds=1),
    )
    with pytest.raises(ChangeError, match="2027-01-15 at the latest"):
        changed_roles(rules=rules, changes=[late], declared=[alice, team], now=now)


def test_the_file_is_read_again_each_time(tmp_path: Path) -> None:
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    file = tmp_path / "days"
    chosen = settings(days=30, file=file)
    for days in (1, 90):
        file.write_text(f" {days}\n")
        assert chosen.latest_end(now=now) == settings(days=days).latest_end(now=now)


@pytest.mark.parametrize("text", ["", "0", "3651", "-1", "two years", "1.5", "²"])
def test_a_file_that_is_not_right_changes_nothing(tmp_path: Path, text: str) -> None:
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    file = tmp_path / "days"
    file.write_text(text)
    chosen = settings(days=30, file=file)
    assert chosen.latest_end(now=now) == settings(days=30).latest_end(now=now)
    file.unlink()
    assert chosen.latest_end(now=now) == settings(days=30).latest_end(now=now)


def test_the_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("POME_OIDC_ISSUER", "POME_LONGEST_ACCESS_DAYS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("POME_LONGEST_ACCESS_DAYS_FILE", raising=False)
    monkeypatch.setenv("POME_DEV_LOGIN", "true")
    assert Settings.from_environment().longest_access_days == 730
    file = tmp_path / "days"
    file.write_text("90\n")
    monkeypatch.setenv("POME_LONGEST_ACCESS_DAYS_FILE", str(file))
    assert Settings.from_environment().longest_access_days == 90
    file.write_text("many")
    with pytest.raises(ValueError, match="from 1 to 3650"):
        Settings.from_environment()
    monkeypatch.setenv("POME_LONGEST_ACCESS_DAYS", "30")
    with pytest.raises(ValueError, match="not both"):
        Settings.from_environment()
