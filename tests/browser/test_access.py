"""Asking for access with the form, and what PostgreSQL then lets the roles do."""

from __future__ import annotations
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
import re
from playwright.sync_api import expect
from tests.browser.app import PomeGrant
from tests.browser.cluster import OTHER_CATALOG
from tests.browser.servers import Servers
from tests.pome_notation.examples import RAW_READ, name

DAY = date.today() + timedelta(days=100)


def test_read_access_is_read_access(app: PomeGrant, servers: Servers) -> None:
    cluster, vera = servers.cluster, name(short="human_vera")
    app.title(text="Who gets read can read, and not write")
    can_read = cluster.can_read(role=vera, schema="raw")
    app.check(what="Vera cannot read raw", found=not can_read)

    app.act_as(user="Ulla User")
    app.open_role(short="human_vera")
    app.choose_access(schema="warehouse_raw", level="read")
    app.form_to_cart.click()
    app.submit(title="Vera reads raw")
    app.act_as(user="Ada Admin")
    app.approve(title="Vera reads raw")

    app.say(text="Reconciles, and tries it in PostgreSQL as Vera")
    servers.reconcile()
    can_read = cluster.can_read(role=vera, schema="raw")
    app.check(what="Vera can read raw", found=can_read)
    can_write = cluster.can_write(role=vera, schema="raw")
    app.check(what="Vera cannot write in raw", found=not can_write)
    can_read = cluster.can_read(role=vera, schema="marts")
    app.check(what="Vera cannot read marts", found=not can_read)


def test_a_request_alone_gives_nothing(app: PomeGrant, servers: Servers) -> None:
    cluster, ivar = servers.cluster, name(short="human_ivar")
    app.title(text="A request that nobody has approved gives nothing")
    app.act_as(user="Ulla User")
    app.open_role(short="human_ivar")
    app.choose_access(schema="warehouse_raw", level="read")
    app.form_to_cart.click()
    app.submit(title="Ivar reads raw")

    approve = app.request(title="Ivar reads raw").get_by_role("button", name="Approve")
    expect(approve).to_have_count(0)
    app.check(what="Ulla cannot approve it", found=True)
    app.say(text="Reconciles, and looks in PostgreSQL")
    servers.reconcile()
    can_read = cluster.can_read(role=ivar, schema="raw")
    app.check(what="Ivar cannot read raw", found=not can_read)
    nothing = cluster.roles()[ivar].member_of == frozenset()
    app.check(what="Ivar is not a member of anything", found=nothing)


def test_only_what_is_approved(app: PomeGrant, servers: Servers) -> None:
    cluster, moa = servers.cluster, name(short="human_moa")
    title = "Moa reads marts and raw"
    app.title(text="One change is approved and the other one rejected")
    app.act_as(user="Ulla User")
    app.open_role(short="human_moa")
    app.choose_access(schema="warehouse_marts", level="read")
    app.choose_access(schema="warehouse_raw", level="read")
    app.form_to_cart.click()
    app.submit(title=title)

    app.act_as(user="Ada Admin")
    app.say(text="Approves marts, and then rejects raw")
    request = app.waiting(title=title)
    changes = request.get_by_role("list", name="Changes").get_by_role("listitem")
    raw = changes.filter(has_text="warehouse_raw_read")
    marts = changes.filter(has_text="warehouse_marts_read")
    raw.get_by_label("Decide this change").uncheck()
    request.get_by_role("button", name="Approve 1").click()
    expect(marts.get_by_text("approved", exact=True)).to_be_visible()
    raw.get_by_label("Decide this change").check()
    request.get_by_role("button", name="Reject").click()
    expect(request).to_have_count(0)

    app.say(text="Reconciles, and tries it in PostgreSQL as Moa")
    servers.reconcile()
    can_read = cluster.can_read(role=moa, schema="marts")
    app.check(what="Moa can read marts", found=can_read)
    can_read = cluster.can_read(role=moa, schema="raw")
    app.check(what="Moa cannot read raw", found=not can_read)


def test_a_request_is_altered_and_submitted_again(
    app: PomeGrant, servers: Servers
) -> None:
    cluster, lisa, page = servers.cluster, name(short="human_lisa"), app.page
    title = "Lisa reads a schema"
    app.title(text="A request goes back to the cart and is altered")
    app.act_as(user="Ulla User")
    app.open_role(short="human_lisa")
    app.choose_access(schema="warehouse_raw", level="read")
    app.form_to_cart.click()
    app.submit(title=title)

    app.say(text="Moves it back, and asks for marts instead of raw")
    request = app.request(title=title)
    request.get_by_role("button", name="Move back to cart").click()
    expect(page.get_by_label("Title")).to_have_value(title)
    app.check(what="The title is still there", found=True)
    page.get_by_role("button", name="Take this out").click()
    app.notation.fill(f"--cluster local\n--role human_lisa -r warehouse_marts:{DAY}")
    app.add_to_cart.click()
    page.get_by_role("button", name="Submit request").click()
    expect(request).to_be_visible()

    app.act_as(user="Ada Admin")
    app.approve(title=title)
    app.say(text="Reconciles, and tries it in PostgreSQL as Lisa")
    servers.reconcile()
    can_read = cluster.can_read(role=lisa, schema="marts")
    app.check(what="Lisa can read marts", found=can_read)
    can_read = cluster.can_read(role=lisa, schema="raw")
    app.check(what="Lisa cannot read raw", found=not can_read)


def test_creates_schemas_in_one_catalog(app: PomeGrant, servers: Servers) -> None:
    cluster, karl = servers.cluster, name(short="human_karl")
    app.title(text="An admin lets Karl create schemas in warehouse")
    can_create = cluster.can_create_schemas(role=karl)
    app.check(what="Karl cannot create a schema", found=not can_create)

    app.act_as(user="Ada Admin")
    app.open_role(short="human_karl")
    app.page.get_by_label("create own schemas in warehouse").check()
    app.page.get_by_role("button", name="Save", exact=True).click()
    expect(app.page.get_by_role("status").filter(has_text="Saved.")).to_be_visible()

    app.say(text="Reconciles, and tries it in PostgreSQL as Karl")
    servers.reconcile()
    can_create = cluster.can_create_schemas(role=karl)
    app.check(what="Karl can create a schema in warehouse", found=can_create)
    can_create = cluster.can_create_schemas(role=karl, catalog=OTHER_CATALOG)
    app.check(what="Karl cannot in another catalog", found=not can_create)


def test_access_ends(app: PomeGrant, servers: Servers) -> None:
    """The app does not take a day that has passed, so it is put in the store."""
    cluster, eva = servers.cluster, name(short="human_eva")
    app.title(text="Access is gone when its last day has passed")
    can_read = cluster.can_read(role=eva, schema="raw")
    app.check(what="Eva can read raw", found=can_read)

    app.say(text="Makes yesterday the last day, without the app")
    role = next(each for each in servers.declared_roles() if each.name == eva)
    yesterday = datetime.now(UTC) - timedelta(days=1)
    servers.declare(role=replace(role, member_until={RAW_READ: yesterday}))
    app.act_as(user="Ulla User")
    app.open_role(short="human_eva")
    tree = app.page.locator("pre").filter(has_text="human_eva")
    expect(tree).to_have_text(re.compile("ended"))
    app.check(what="The app says that it has ended", found=True)

    app.say(text="Reconciles, and tries it in PostgreSQL as Eva")
    servers.reconcile()
    can_read = cluster.can_read(role=eva, schema="raw")
    app.check(what="Eva can no longer read raw", found=not can_read)
