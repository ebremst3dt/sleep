"""Every option of Pome notation, in an import and in a request, with the long flags. From
the top folder: python -m clips.pome_notation"""

from __future__ import annotations
from datetime import date, timedelta
import re
from clips.recorder import recorded

PEOPLE: dict[str, tuple[str, ...]] = {
    "human_anna": ("analyst", "warehouse_raw_write"),
    "human_erik": ("engineer",),
    "human_maria": ("analyst",),
}
DAY = date.today() + timedelta(days=90)
# Each with what is said before it is written.
IMPORTED = (
    ("First the cluster that the roles are in", "--cluster local\n"),
    ("What follows a # is a comment", "# The team that makes the reports\n"),
    (
        "A role, with a comment that is kept on it",
        '--role reporting --comment "Makes the reports"\n',
    ),
    (
        "The team gets everything that its parent role analyst has, until the last day",
        f"  --parent analyst:{DAY}\n",
    ),
    (
        "Read the schema finance in the catalog warehouse",
        f"  --read warehouse_finance:{DAY}\n",
    ),
    (
        "Read and write in the schema marts",
        f"  --read-write warehouse_marts:{DAY}\n\n",
    ),
    (
        "human_ starts the name of a person's role. --id says whose it is",
        "--role human_sara --id SE2321000016-AB12\n",
    ),
    ("At most 5 connections at once", "  --connection-limit 5\n"),
    ("The last day that Sara's password works", f"  --password-exp {DAY}\n"),
    ("Sara is in the team", f"  --parent reporting:{DAY}\n"),
    (
        "Sara may create schemas in the catalog warehouse",
        f"  --create warehouse:{DAY}\n",
    ),
    ("With a * Sara may create catalogs. This has no last day", "  --create *\n"),
    (
        "As a granter, Sara decides who is in the team",
        f"  --granter reporting:{DAY}",
    ),
)
REQUESTED = (
    ("In a request, what you do not write stays", "--cluster local\n"),
    ("Anna can write in raw, and now only needs to read it", "--role human_anna\n"),
    (
        "So :remove takes the old access away",
        "  --read-write warehouse_raw:remove\n",
    ),
    ("And this asks for the new", f"  --read warehouse_raw:{DAY}"),
)


def main() -> None:
    with recorded(name="pome-notation", user="ada", people=PEOPLE) as clip:
        page = clip.page
        tabs = page.get_by_role("navigation", name="Main")
        clip.say(text="Every option in Pome notation")
        clip.say(text="An admin can import roles as text, under Admin")
        clip.click(at=tabs.get_by_role("link", name="Admin"))

        text = page.get_by_label("Roles in Pome notation")
        text.evaluate("each => each.style.height = '25rem'")  # room for all of it
        clip.click(at=text)
        clip.step_aside(within=text)
        for said, written in IMPORTED:
            clip.say(text=said)
            clip.write_more(into=text, text=written)

        clip.say(text="Before anything is saved, it shows what will change")
        clip.click(at=page.get_by_role("button", name="Import…"))
        dialog = page.get_by_role("dialog", name="Import")
        clip.point(at=dialog.get_by_text("human_sara").first)
        clip.say(text="Two new roles, who Sara is, and what Sara is a granter of")
        clip.click(at=dialog.get_by_role("button", name="Import", exact=True))
        page.get_by_text("Imported.").wait_for()

        clip.say(text="Here is Sara, with everything that comes from the team")
        clip.click(at=tabs.get_by_role("link", name="Roles"))
        roles = page.get_by_role("navigation", name="Roles")
        clip.click(at=roles.get_by_role("link", name=re.compile("^human_sara")))
        clip.point(at=page.locator("pre").first)
        page.wait_for_timeout(2500)

        clip.say(text="Anyone can ask for access in the same way, under Advanced")
        clip.click(at=page.get_by_role("button", name="Advanced").first)
        text = page.get_by_label("What to ask for, in Pome notation")
        text.fill("")
        clip.click(at=text)
        clip.step_aside(within=text)
        for said, written in REQUESTED:
            clip.say(text=said)
            clip.write_more(into=text, text=written)
        clip.point(at=page.get_by_label("What it asks for"))
        clip.say(text="This is what it asks for. Add it to your cart, and check out")
        advanced = page.locator("section").filter(has=text)
        clip.click(at=advanced.get_by_role("button", name="Add to cart"))

        clip.say(text="Press p to see all the options")
        clip.press(key="p")
        guide = page.get_by_role("dialog", name="Pome notation")
        clip.step_aside(within=guide)
        guide.get_by_role("heading", name="What it gets").evaluate(
            "each => each.scrollIntoView({behavior: 'smooth', block: 'start'})"
        )
        clip.say(text="The short flags mean the same as the long ones")
        page.wait_for_timeout(2500)


if __name__ == "__main__":
    main()
