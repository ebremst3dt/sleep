"""Someone who decides the members of a role, without being an admin."""

from __future__ import annotations
from playwright.sync_api import expect
from tests.browser.app import PomeGrant
from tests.browser.servers import Servers
from tests.pome_notation.examples import name


def test_a_granter_adds_and_removes_a_person(app: PomeGrant, servers: Servers) -> None:
    cluster, per, page = servers.cluster, name(short="human_per"), app.page
    greta = name(short="human_greta")
    app.title(text="A granter adds a person to a role, and removes them")
    app.act_as(user="Ulla User")  # once, so that the app knows of them
    app.act_as(user="Ada Admin")

    app.say(text="Says that human_greta is Ulla's")
    app.open_tab(tab="People")
    ulla = page.get_by_role("row").filter(has_text="Ulla User")
    app.pick(field=ulla.get_by_label("Add a role"), role="human_greta")
    expect(ulla.get_by_role("link", name="human_greta")).to_be_visible()

    app.say(text="Makes human_greta a granter of engineer")
    app.open_role(short="engineer")
    app.pick(field=page.get_by_label("Add a granter"), role="human_greta")
    stop = page.get_by_role("button", name="human_greta is no longer a granter")
    expect(stop).to_be_visible()

    app.act_as(user="Ulla User")
    app.open_role(short="engineer")
    add = page.get_by_label("Add a member")
    add.fill("human_greta")
    expect(page.get_by_text("No role to add")).to_be_visible()
    app.check(what="Ulla cannot add herself", found=True)
    app.say(text="Adds Per, without a request")
    app.pick(field=add, role="human_per")
    remove = page.get_by_role("button", name="Remove human_per from engineer")
    expect(remove).to_be_visible()

    app.say(text="Reconciles, and tries it in PostgreSQL as Per")
    servers.reconcile()
    can_write = cluster.can_write(role=per, schema="marts")
    app.check(what="Per can write in marts, as engineers can", found=can_write)
    nothing = cluster.roles()[greta].member_of == frozenset()
    app.check(what="Greta has not got any access herself", found=nothing)

    app.say(text="Ulla removes Per")
    remove.click()
    expect(remove).to_have_count(0)
    app.say(text="Reconciles, and tries it again")
    servers.reconcile()
    can_write = cluster.can_write(role=per, schema="marts")
    app.check(what="Per can no longer write in marts", found=not can_write)
