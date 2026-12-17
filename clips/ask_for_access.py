"""How to ask for access with the form. From the top folder: python -m clips.ask_for_access"""

from __future__ import annotations
from datetime import date, timedelta
import re
from clips.recorder import recorded

PEOPLE: dict[str, tuple[str, ...]] = {
    "human_anna": ("analyst",),
    "human_erik": ("engineer",),
    "human_maria": ("analyst",),
    "human_oskar": ("engineer",),
}


def main() -> None:
    with recorded(name="ask-for-access", user="ulla", people=PEOPLE) as clip:
        page = clip.page
        clip.say(text="How to ask for access")
        clip.say(text="Choose the role that needs it")
        roles = page.get_by_role("navigation", name="Roles")
        clip.click(at=roles.get_by_role("link", name="human_anna"))

        clip.say(text="Choose what it needs: read or write")
        levels = page.get_by_role("radiogroup", name="Access to warehouse_raw")
        clip.click(at=levels.get_by_label("read"))

        clip.say(
            text="All access has a last day. Set it to when it is no longer needed"
        )
        day = date.today() + timedelta(days=90)
        clip.set_day(into=page.get_by_label("Last day of warehouse_raw"), day=str(day))

        clip.point(at=page.locator("pre").get_by_text("changed"))
        clip.say(text="The access tree shows what will change")

        clip.say(text="Add it to your cart, and check out")
        clip.click(at=page.get_by_role("button", name="Add to cart"))
        clip.click(at=page.get_by_role("link", name=re.compile("^Checkout")).first)

        clip.say(text="Give it a title, and say why it is needed")
        clip.write(
            into=page.get_by_label("Title"), text="Raw data for the spring report"
        )
        clip.write(
            into=page.get_by_label("Why"),
            text="Anna checks the numbers in the report against the raw data.",
        )
        clip.click(at=page.get_by_role("button", name="Submit request"))

        clip.say(text="Done! An admin reviews it, and you can follow it here")


if __name__ == "__main__":
    main()
