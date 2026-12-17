from __future__ import annotations
from collections.abc import Generator
from playwright.sync_api import Page
import pytest
from tests.browser.app import PomeGrant
from tests.browser.cluster import PEOPLE
from tests.browser.servers import Servers, running_servers


@pytest.fixture(scope="session")
def servers(tmp_path_factory: pytest.TempPathFactory) -> Generator[Servers]:
    logs = tmp_path_factory.mktemp("logs")
    with running_servers(logs=logs, people=PEOPLE) as servers:
        yield servers


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict[str, object]) -> dict[str, object]:
    return browser_context_args | {
        "timezone_id": "Europe/Stockholm",
        "viewport": {"width": 1400, "height": 850},
    }


@pytest.fixture
def app(servers: Servers, page: Page, pytestconfig: pytest.Config) -> PomeGrant:
    page.goto(servers.pomegrant)
    return PomeGrant(page=page, pause=int(pytestconfig.getoption("--slowmo") or 0))
