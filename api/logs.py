from __future__ import annotations
from datetime import datetime
from enum import StrEnum
import logging
import sys
from api.config import Config

# %(name)s is the module, such as api.reconciling.planning.plan, and
# %(filename)s:%(lineno)d the line in it that the message comes from.
# Every line starts with the time, to the second: see timestamp.
DATE_FORMAT = "%Y%m%d %H:%M:%S"
LOG_FORMAT = "%(levelname)s %(name)s %(filename)s:%(lineno)d: %(message)s"


class Colour(StrEnum):
    """No PostgreSQL equivalent: a colour a terminal can show text in. Each value is
    the number that turns the colour on."""

    RED = "31"
    GREEN = "32"
    YELLOW = "33"
    BLUE = "34"
    # A pale green from the 256 colours: the basic light green, 92, is too close to
    # GREEN in many terminal themes.
    LIGHT_GREEN = "38;5;157"
    LIGHT_BLUE = "94"
    PINK = "38;5;213"  # from the 256 colours: the basic 16 have no pink


def coloured(text: str, colour: Colour) -> str:
    """Only for a terminal: written to a file or a pipe, the colour codes would end
    up in the saved output. Check isatty() of the stream first."""
    return f"\033[{colour}m{text}\033[0m"


def timestamp(moment: datetime, colour: bool) -> str:
    """What every row starts with, such as [20261209 10:15:02]. Light blue with colour,
    which is only for a terminal."""
    text = f"[{moment:{DATE_FORMAT}}]"
    return coloured(text=text, colour=Colour.LIGHT_BLUE) if colour else text


class _ColouredOnTerminal(logging.Formatter):
    """Puts the timestamp in front of each line. On a terminal the timestamp is
    light blue, a warning is yellow, and a message about an orphaned role, which
    is logged with extra={"orphaned": True}, is pink."""

    def format(self, record: logging.LogRecord) -> str:
        colour = sys.stderr.isatty()
        line = super().format(record)
        if colour and getattr(record, "orphaned", False):
            line = coloured(text=line, colour=Colour.PINK)
        elif colour and record.levelno == logging.WARNING:
            line = coloured(text=line, colour=Colour.YELLOW)
        return f"{timestamp(moment=datetime.fromtimestamp(record.created), colour=colour)} {line}"


def setup_logging(config: Config) -> None:
    """Sends log messages to stderr: INFO and above, and also DEBUG for everything
    when config.debug is set, or for one step when its own setting is. On a terminal
    the timestamp is light blue, a warning is yellow and an orphaned role is pink. Call
    it once, when the program starts."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_ColouredOnTerminal(fmt=LOG_FORMAT))
    logging.basicConfig(
        level=logging.DEBUG if config.debug else logging.INFO, handlers=[handler]
    )
    if config.debug_read:
        logging.getLogger("api.reconciling.reading").setLevel(logging.DEBUG)
    if config.debug_plan:
        logging.getLogger("api.reconciling.planning").setLevel(logging.DEBUG)
    if config.debug_apply:
        logging.getLogger("api.reconciling.writing").setLevel(logging.DEBUG)
