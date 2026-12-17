"""Records a clip of the app: a task that is done in a browser, with a caption and a mouse
pointer, as an MP4. The clips are scripts, so they can be recorded again when the app has
changed."""

from __future__ import annotations
import base64
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from playwright.sync_api import CDPSession, Locator, Page, sync_playwright
from tests.browser.servers import running_servers

OUT = Path(__file__).parent / "out"
SIZE = {"width": 1440, "height": 900}
MOVE = 700  # milliseconds that the pointer takes to get somewhere

# What is only there while it is recorded. The dev users are not in the real app.
_STAGE = """
() => {
    const style = document.createElement('style');
    style.textContent = `
        /* who to act as, and the key for the next user, which is the last but one */
        footer .dev, footer .keys button:nth-last-child(2) { display: none !important; }
        /* popovers, so that they can be shown above an open dialog: see _raise */
        #caption, #pointer { margin: 0; border: 0; overflow: visible; }
        #caption {
            position: fixed; inset: 14px auto auto 50%; transform: translateX(-50%);
            width: max-content; max-width: 560px; padding: 10px 20px;
            border-radius: 10px; background: #ffc83d; color: #1c0b0e;
            font: 600 17px/1.35 system-ui; text-align: center; pointer-events: none;
            box-shadow: 0 6px 24px rgba(0, 0, 0, 0.5); transition: opacity 0.25s;
        }
        #pointer {
            position: fixed; inset: 0 auto auto 0; padding: 0; background: none;
            pointer-events: none;
            transform: translate(760px, 480px);
            transition: transform ${MOVE}ms cubic-bezier(0.4, 0, 0.2, 1);
            filter: drop-shadow(0 2px 3px rgba(0, 0, 0, 0.6));
        }
        #pointer.down::after {
            content: ''; position: absolute; left: -16px; top: -16px; width: 36px;
            height: 36px; border-radius: 50%; border: 3px solid #ffc83d;
            animation: ring 0.45s ease-out forwards;
        }
        @keyframes ring { from { transform: scale(0.3); } to { transform: scale(1.3); opacity: 0; } }
    `;
    const caption = document.createElement('div');
    caption.id = 'caption';
    caption.style.opacity = '0';
    const pointer = document.createElement('div');
    pointer.id = 'pointer';
    pointer.innerHTML = `<svg width="26" height="30" viewBox="0 0 26 30">
        <path d="M2 2v22l6-5 4 9 4-2-4-8h8z" fill="#fff" stroke="#000" stroke-width="1.6"
            stroke-linejoin="round"/></svg>`;
    document.head.append(style);
    for (const each of [caption, pointer]) {
        each.setAttribute('aria-hidden', 'true');
        each.popover = 'manual';
        document.body.append(each);
        each.showPopover();
    }
}
""".replace("${MOVE}", str(MOVE))


@dataclass(frozen=True)
class _Frame:
    file: Path
    at: float  # seconds


@dataclass
class Clip:
    page: Page
    _session: CDPSession
    _folder: Path
    _frames: list[_Frame] = field(default_factory=list)

    def _raise(self) -> None:
        """Puts the caption and the pointer above a dialog that has opened."""
        self.page.evaluate(
            """() => {
                for (const id of ['caption', 'pointer']) {
                    const each = document.getElementById(id);
                    each.hidePopover();
                    each.showPopover();
                }
            }"""
        )

    def say(self, text: str) -> None:
        """Stays until the next one. There is time to read it before anything happens."""
        self.page.evaluate(
            """text => {
                const caption = document.getElementById('caption');
                caption.textContent = text;
                caption.style.opacity = '1';
            }""",
            text,
        )
        self.page.wait_for_timeout(900 + 45 * len(text))

    def point(self, at: Locator) -> None:
        at.scroll_into_view_if_needed()
        box = at.bounding_box()
        assert box is not None
        self._move(
            x=box["x"] + min(box["width"] / 2, 60), y=box["y"] + box["height"] / 2
        )

    def step_aside(self, within: Locator) -> None:
        """The pointer goes to the bottom right of it, so that it hides no text."""
        box = within.bounding_box()
        assert box is not None
        self._move(x=box["x"] + box["width"] - 90, y=box["y"] + box["height"] - 45)

    def _move(self, x: float, y: float) -> None:
        self.page.evaluate(
            """([x, y]) => {
                const pointer = document.getElementById('pointer');
                pointer.style.transform = `translate(${x}px, ${y}px)`;
            }""",
            [x, y],
        )
        self.page.wait_for_timeout(MOVE + 150)

    def click(self, at: Locator) -> None:
        self.point(at=at)
        self.page.evaluate(
            """() => {
                const pointer = document.getElementById('pointer');
                pointer.classList.remove('down');
                void pointer.offsetWidth;
                pointer.classList.add('down');
            }"""
        )
        self.page.wait_for_timeout(200)
        at.click()
        self.page.wait_for_timeout(100)
        self._raise()
        self.page.wait_for_timeout(500)

    def write(self, into: Locator, text: str) -> None:
        self.click(at=into)
        into.press_sequentially(text, delay=55)
        self.page.wait_for_timeout(400)

    def write_more(self, into: Locator, text: str) -> None:
        """Goes on where write stopped."""
        into.press_sequentially(text, delay=45)
        self.page.wait_for_timeout(700)

    def press(self, key: str) -> None:
        """A key of the app, such as p, which does nothing while a field has the focus."""
        self.page.evaluate("document.activeElement?.blur()")
        self.page.keyboard.press(key)
        self.page.wait_for_timeout(100)
        self._raise()
        self.page.wait_for_timeout(500)

    def set_day(self, into: Locator, day: str) -> None:
        self.point(at=into)
        into.fill(day)
        self.page.wait_for_timeout(700)

    def _start(self) -> None:
        self._session.on("Page.screencastFrame", self._keep)
        self._session.send(
            "Page.startScreencast",
            {"format": "jpeg", "quality": 95, "maxWidth": 2880, "maxHeight": 1800},
        )

    def _keep(self, sent: dict[str, object]) -> None:
        metadata = sent["metadata"]
        assert isinstance(metadata, dict)
        file = self._folder / f"{len(self._frames):05}.jpg"
        file.write_bytes(base64.b64decode(str(sent["data"])))
        self._frames.append(_Frame(file=file, at=float(metadata["timestamp"])))
        self._session.send("Page.screencastFrameAck", {"sessionId": sent["sessionId"]})

    def _save(self, to: Path) -> None:
        """A frame is only sent when something has changed, so each has its own length."""
        self.page.wait_for_timeout(1500)
        self._session.send("Page.stopScreencast")
        lines = ["ffconcat version 1.0"]
        ends = [frame.at for frame in self._frames[1:]] + [self._frames[-1].at + 2]
        for frame, end in zip(self._frames, ends, strict=True):
            lines += [f"file {frame.file.name}", f"duration {end - frame.at:.4f}"]
        lines.append(f"file {self._frames[-1].file.name}")
        listed = self._folder / "frames.txt"
        listed.write_text("\n".join(lines))
        command = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-i", str(listed)]
        command += ["-vf", "scale=1920:1200:flags=lanczos,fps=30,format=yuv420p"]
        command += ["-c:v", "libx264", "-crf", "20", "-preset", "slow"]
        command += ["-movflags", "+faststart", str(to)]
        subprocess.run(command, check=True)


@contextmanager
def recorded(
    name: str, user: str, people: Mapping[str, tuple[str, ...]]
) -> Generator[Clip]:
    """Saves clips/out/<name>.mp4 at the end. user is the id of one of
    gui.server.login.DEV_USERS, and people is who is in the cluster."""
    OUT.mkdir(exist_ok=True)
    with (
        TemporaryDirectory() as temporary,
        running_servers(logs=Path(temporary), people=people) as servers,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport={"width": SIZE["width"], "height": SIZE["height"]},
            device_scale_factor=2,
            timezone_id="Europe/Stockholm",
            color_scheme="dark",
        )
        context.add_init_script(f"localStorage.setItem('pomegrant_dev_user', '{user}')")
        page = context.new_page()
        page.goto(servers.pomegrant)
        page.get_by_role("navigation", name="Roles").wait_for()
        page.evaluate(_STAGE)
        frames = Path(temporary) / "frames"
        frames.mkdir()
        clip = Clip(page=page, _session=context.new_cdp_session(page), _folder=frames)
        clip._start()
        yield clip
        clip._save(to=OUT / f"{name}.mp4")
        browser.close()
