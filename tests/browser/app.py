"""What a person does in PomeGrant, in a browser."""

from __future__ import annotations
from dataclasses import dataclass
import re
from playwright.sync_api import Locator, Page, expect

# The box at the bottom right, for whoever watches. It is in nobody's way: it cannot be
# clicked, and the tests do not find it.
_SAY = """
([line, kind]) => {
    let box = document.getElementById('test-says');
    if (!box) {
        box = document.createElement('div');
        box.id = 'test-says';
        box.setAttribute('aria-hidden', 'true');
        box.style.cssText = `position: fixed; right: 16px; bottom: 96px; z-index: 1000;
            width: 400px; padding: 12px 16px; border-radius: 10px; background: #fffdf5;
            color: #222; font: 14px/1.5 system-ui; pointer-events: none;
            box-shadow: 0 6px 28px rgba(0, 0, 0, 0.6); border: 2px solid #ffc83d;`;
        document.body.append(box);
    }
    if (kind === 'title') box.replaceChildren();
    for (const each of box.children) {
        if (each.dataset.kind === 'step') each.style.opacity = '0.5';
    }
    const row = document.createElement('div');
    row.dataset.kind = kind;
    row.textContent = line;
    if (kind !== 'step') row.style.fontWeight = '700';
    if (kind === 'right') row.style.color = '#17692f';
    if (kind === 'wrong') row.style.color = '#b00020';
    box.append(row);
    // The title stays, and the latest lines under it.
    while (box.children.length > 9) box.children[1].remove();
}
"""


@dataclass(frozen=True)
class PomeGrant:
    page: Page
    # How long each line in the box can be read, in milliseconds. 0 = nobody watches.
    pause: int

    def _show(self, line: str, kind: str) -> None:
        self.page.evaluate(_SAY, [line, kind])
        self.page.wait_for_timeout(self.pause)

    def title(self, text: str) -> None:
        self._show(line=text, kind="title")

    def say(self, text: str) -> None:
        self._show(line=text, kind="step")

    def check(self, what: str, found: bool) -> None:
        """Fails the test when it was not found to be so."""
        mark, kind = ("✓", "right") if found else ("✗", "wrong")
        self._show(line=f"{mark} {what}", kind=kind)
        assert found, what

    def act_as(self, user: str) -> None:
        """One of gui.server.login.DEV_USERS, by its name."""
        self.say(text=f"Switches to {user}")
        choose = self.page.get_by_label("act as")
        option = choose.locator("option").filter(has_text=user)
        choose.select_option(value=option.get_attribute("value"))
        shown = self.page.get_by_role("banner").get_by_text(user)
        expect(shown).to_be_visible()

    def open_tab(self, tab: str) -> None:
        main = self.page.get_by_role("navigation", name="Main")
        main.get_by_role("link", name=tab).click()

    def open_role(self, short: str) -> None:
        self.open_tab(tab="Roles")
        roles = self.page.get_by_role("navigation", name="Roles")
        roles.get_by_role("link", name=re.compile(rf"^{short}\*?$")).click()
        heading = self.page.get_by_role("heading", name=short, exact=True)
        expect(heading).to_be_visible()

    def choose_access(self, schema: str, level: str) -> None:
        """In the form of the role that is open: none, read or write."""
        levels = self.page.get_by_role("radiogroup", name=f"Access to {schema}")
        levels.get_by_label(level).check()

    def pick(self, field: Locator, role: str) -> None:
        """In a field that suggests roles."""
        field.fill(role)
        self.page.get_by_role("option", name=role, exact=True).click()

    @property
    def form_to_cart(self) -> Locator:
        """The button in the form of the role that is open."""
        form = self.page.locator("form").filter(has_text="Parent roles")
        return form.get_by_role("button", name=re.compile("^(Add to|Update) cart$"))

    def request(self, title: str) -> Locator:
        return self.page.get_by_role("article", name=title)

    def waiting(self, title: str) -> Locator:
        """The same, on the list of the ones that wait."""
        self.open_tab(tab="Requests")
        self.page.get_by_role("button", name=re.compile("^Waiting")).click()
        return self.request(title=title)

    @property
    def notation(self) -> Locator:
        return self.page.get_by_label("What to ask for, in Pome notation")

    @property
    def add_to_cart(self) -> Locator:
        """The button under the notation. The form has one too."""
        advanced = self.page.locator("section").filter(has=self.notation)
        return advanced.get_by_role("button", name="Add to cart")

    def write(self, text: str) -> None:
        """Under Advanced, without adding it."""
        self.say(text="Writes a request in Pome notation, under Advanced")
        self.open_tab(tab="Roles")
        self.page.get_by_role("button", name="Advanced").first.click()
        if self.pause:
            self.notation.fill("")
            self.notation.press_sequentially(text, delay=60)
        else:
            self.notation.fill(text)

    def submit(self, title: str) -> None:
        """What is in the cart."""
        self.say(text=f"Checks out and submits “{title}”")
        symbol = self.page.get_by_role("button", name=re.compile("^Cart, [1-9]"))
        expect(symbol).to_be_visible()
        cart = self.page.get_by_role("complementary", name="Cart")
        if not cart.is_visible():  # it opens by itself after a new role
            symbol.click()
        cart.get_by_role("link", name="Checkout").click()
        self.page.get_by_label("Title").fill(title)
        self.page.get_by_label("Why").fill("A test in a browser")
        self.page.get_by_role("button", name="Submit request").click()
        expect(self.request(title=title)).to_be_visible()

    def approve(self, title: str) -> None:
        self.say(text=f"Approves “{title}”")
        request = self.waiting(title=title)
        request.get_by_role("button", name="Approve").click()
        # It is no longer among the ones that wait.
        expect(request).to_have_count(0)
        self.page.get_by_role("button", name=re.compile("^Approved")).click()
        expect(request).to_be_visible()
