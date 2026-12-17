"""Requests in Pome notation, from the browser to what PostgreSQL lets the roles do."""

from __future__ import annotations
from datetime import date, timedelta
from playwright.sync_api import expect
from tests.browser.app import PomeGrant
from tests.browser.servers import Servers
from tests.pome_notation.examples import name

DAY = date.today() + timedelta(days=100)
ALICE = name(short="human_alice")


def test_every_flag_of_a_request_has_its_effect(
    app: PomeGrant, servers: Servers
) -> None:
    cluster, nora = servers.cluster, name(short="human_nora")
    app.title(text="Every flag of a request has its effect")
    app.say(text="Looks in PostgreSQL before anything is done")
    app.check(what="Nora does not exist", found=nora not in cluster.roles())
    alice_reads = cluster.can_read(role=ALICE, schema="raw")
    app.check(what="Alice can read raw", found=alice_reads)

    app.act_as(user="Ulla User")
    app.write(
        text=f"""--cluster local
--role human_nora
  -c *
  -c warehouse:{DAY}
  -p engineer:{DAY}
  -r warehouse_finance:{DAY}
  -rw warehouse_raw:{DAY}
--role human_alice
  -r warehouse_raw:remove"""
    )
    asks = app.page.get_by_label("What it asks for").get_by_role("listitem")
    expect(asks).to_have_count(6)
    app.add_to_cart.click()
    app.submit(title="Nora starts")

    app.say(text="Nobody has approved it. Reconciles, and looks in PostgreSQL")
    servers.reconcile()
    app.check(what="Nora does not exist", found=nora not in cluster.roles())
    alice_reads = cluster.can_read(role=ALICE, schema="raw")
    app.check(what="Alice can still read raw", found=alice_reads)

    app.act_as(user="Ada Admin")
    app.approve(title="Nora starts")
    app.say(text="Reconciles, and tries it in PostgreSQL as Nora and as Alice")
    servers.reconcile()

    role = cluster.roles()[nora]
    for what, found in (
        ("Nora can log in", role.login),
        ("-c *: can create catalogs", role.create_catalog),
        ("-c warehouse: can create schemas", cluster.can_create_schemas(role=nora)),
        (
            "-p engineer: can write in marts, as engineers can",
            cluster.can_write(role=nora, schema="marts"),
        ),
        ("-r: can read finance", cluster.can_read(role=nora, schema="finance")),
        (
            "-r: cannot write in finance",
            not cluster.can_write(role=nora, schema="finance"),
        ),
        ("-rw: can read raw", cluster.can_read(role=nora, schema="raw")),
        ("-rw: can write in raw", cluster.can_write(role=nora, schema="raw")),
        (
            ":remove: Alice can no longer read raw",
            not cluster.can_read(role=ALICE, schema="raw"),
        ),
        (
            "Alice can still read finance, through analyst",
            cluster.can_read(role=ALICE, schema="finance"),
        ),
    ):
        app.check(what=what, found=found)


def test_the_form_and_the_notation_give_the_same(
    app: PomeGrant, servers: Servers
) -> None:
    page = app.page
    app.title(text="The form and the notation give the same")
    app.act_as(user="Ulla User")

    app.say(text="Asks for Finn with the form")
    app.open_tab(tab="Roles")
    page.get_by_role("link", name="New role").click()
    page.get_by_label("Name", exact=True).fill("human_finn")
    page.get_by_label("Can log in").check()
    app.choose_access(schema="warehouse_raw", level="read")
    page.get_by_label("Last day of warehouse_raw").fill(str(DAY))
    app.choose_access(schema="warehouse_marts", level="write")
    page.get_by_label("Last day of warehouse_marts").fill(str(DAY))
    page.get_by_label("create own schemas in warehouse").check()
    page.get_by_label("Last day of warehouse", exact=True).fill(str(DAY))
    app.pick(field=page.get_by_label("Add a parent role"), role="analyst")
    page.get_by_label("Last day of analyst").fill(str(DAY))
    app.form_to_cart.click()
    app.submit(title="Finn, with the form")

    app.say(text="Asks for the same for Tess, with the notation")
    app.write(
        text=f"""--cluster local
--role human_tess
  -r warehouse_raw:{DAY}
  -rw warehouse_marts:{DAY}
  -c warehouse:{DAY}
  -p analyst:{DAY}"""
    )
    app.add_to_cart.click()
    app.submit(title="Tess, with the notation")

    app.act_as(user="Ada Admin")
    app.approve(title="Finn, with the form")
    app.approve(title="Tess, with the notation")

    # The end dates are not in PostgreSQL, so they are compared in what is declared.
    declared = {role.name: role for role in servers.declared_roles()}
    finn = declared[name(short="human_finn")]
    tess = declared[name(short="human_tess")]
    assert len(finn.member_until) == 4
    same_ends = finn.member_until == tess.member_until
    app.check(what="Both have the same last days", found=same_ends)

    app.say(text="Reconciles, and compares them in PostgreSQL")
    servers.reconcile()
    in_cluster = servers.cluster.roles()
    assert len(in_cluster[finn.name].member_of) == 4
    same = in_cluster[finn.name] == in_cluster[tess.name]
    app.check(what="Both are in the same 4 roles, and can log in", found=same)


def test_nothing_is_added_when_a_line_is_wrong(
    app: PomeGrant, servers: Servers
) -> None:
    servers.reconcile()  # what another test may have left to do
    before = servers.cluster.roles()

    app.title(text="Nothing is added when a line is wrong")
    app.act_as(user="Uno User")
    app.write(
        text=f"""--cluster local
--role human_olle
  -r warehouse_raw:{DAY}
  -r warehouse_nope:{DAY}"""
    )
    wrong = app.page.get_by_label("What is wrong in the text").get_by_role("listitem")
    expect(wrong).to_have_text("line 4 there is no schema warehouse_nope")
    app.check(what="Line 4 is marked as wrong", found=True)
    expect(app.add_to_cart).to_be_disabled()
    cart = app.page.get_by_role("button", name="Cart, 0 changes")
    expect(cart).to_be_visible()
    app.check(what="“Add to cart” is off, and the cart is empty", found=True)

    app.say(text="Reconciles, and looks in PostgreSQL")
    servers.reconcile()
    unchanged = servers.cluster.roles() == before
    app.check(what="Nothing has changed", found=unchanged)


def test_from_write_to_read(app: PomeGrant, servers: Servers) -> None:
    cluster, sven = servers.cluster, name(short="human_sven")
    app.title(text="From write to read, with :remove")
    can_write = cluster.can_write(role=sven, schema="raw")
    app.check(what="Sven can write in raw", found=can_write)

    app.act_as(user="Ulla User")
    app.write(
        text=f"""--cluster local
--role human_sven
  -rw warehouse_raw:remove
  -r warehouse_raw:{DAY}"""
    )
    app.add_to_cart.click()
    app.submit(title="Sven only reads")
    app.act_as(user="Ada Admin")
    app.approve(title="Sven only reads")

    app.say(text="Reconciles, and tries it in PostgreSQL as Sven")
    servers.reconcile()
    can_read = cluster.can_read(role=sven, schema="raw")
    app.check(what="Sven can still read raw", found=can_read)
    can_write = cluster.can_write(role=sven, schema="raw")
    app.check(what="Sven can no longer write in raw", found=not can_write)
