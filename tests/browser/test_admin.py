"""What only an admin does: deletes roles, imports and restores."""

from __future__ import annotations
from datetime import date, timedelta
from playwright.sync_api import expect
from tests.browser.app import PomeGrant
from tests.browser.servers import Servers
from tests.pome_notation.examples import name

DAY = date.today() + timedelta(days=100)


def _delete(app: PomeGrant, short: str) -> None:
    app.say(text=f"Deletes {short}")
    app.open_role(short=short)
    app.page.get_by_role("button", name="Delete role…").click()
    sure = app.page.get_by_role("alertdialog", name="Delete role")
    sure.get_by_role("button", name="Delete role").click()
    roles = app.page.get_by_role("navigation", name="Roles")
    expect(roles.get_by_role("link", name=short)).to_have_count(0)


def test_a_deleted_role_is_dropped_or_locked_out(
    app: PomeGrant, servers: Servers
) -> None:
    cluster = servers.cluster
    tom, rune = name(short="human_tom"), name(short="human_rune")
    app.title(text="A deleted role is dropped, or locked out if it owns something")
    app.say(text="Gives Rune a table in PostgreSQL")
    cluster.create_table_of(role=rune, table="notes")
    before = cluster.roles()
    both = before[tom].login and before[rune].login
    app.check(what="Tom and Rune can log in", found=both)

    app.act_as(user="Ada Admin")
    _delete(app=app, short="human_tom")
    _delete(app=app, short="human_rune")

    app.say(text="Reconciles, and looks in PostgreSQL")
    servers.reconcile()
    after = cluster.roles()
    app.check(what="Tom is gone", found=tom not in after)
    app.check(what="Rune cannot log in", found=not after[rune].login)
    nothing = after[rune].member_of == frozenset()
    app.check(what="Rune is not a member of anything", found=nothing)
    owns = cluster.owner_of(table="notes") == rune
    app.check(what="Rune still owns the table", found=owns)


def test_a_restore_undoes_an_import(app: PomeGrant, servers: Servers) -> None:
    cluster, page = servers.cluster, app.page
    hugo, inga = name(short="human_hugo"), name(short="human_inga")
    app.title(text="An import, and then the snapshot from before it")
    servers.reconcile()  # what another test may have left to do
    before = cluster.roles()
    declared = servers.declared_roles()

    app.act_as(user="Ada Admin")
    app.say(text="Imports: Inga is new, and Hugo goes from analyst to raw")
    app.open_tab(tab="Admin")
    page.get_by_label("Roles in Pome notation").fill(
        f"""--cluster local
--role human_inga
  -p engineer:{DAY}
--role human_hugo
  -r warehouse_raw:{DAY}"""
    )
    page.get_by_role("button", name="Import…").click()
    sure = page.get_by_role("dialog", name="Import")
    sure.get_by_role("button", name="Import", exact=True).click()
    expect(page.get_by_text("Imported.")).to_be_visible()

    app.say(text="Reconciles, and tries it in PostgreSQL")
    servers.reconcile()
    can_write = cluster.can_write(role=inga, schema="marts")
    app.check(what="Inga can write in marts", found=can_write)
    can_read = cluster.can_read(role=hugo, schema="raw")
    app.check(what="Hugo can read raw", found=can_read)
    can_read = cluster.can_read(role=hugo, schema="finance")
    app.check(what="Hugo can no longer read finance", found=not can_read)

    app.say(text="Restores the snapshot from before the import")
    snapshot = page.get_by_role("row").filter(has_text="before an import")
    snapshot.get_by_role("button", name="Restore…").click()
    sure = page.get_by_role("dialog", name="Restore the snapshot")
    sure.get_by_role("button", name="Restore", exact=True).click()
    expect(page.get_by_text("Restored.")).to_be_visible()

    same = servers.declared_roles() == declared
    app.check(what="Everything is declared as it was", found=same)
    app.say(text="Reconciles, and looks in PostgreSQL")
    servers.reconcile()
    app.check(what="Every role is as it was", found=cluster.roles() == before)
