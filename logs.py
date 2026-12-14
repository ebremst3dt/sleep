from __future__ import annotations
from enum import StrEnum
import logging
import sys
from config import Config

# %(name)s is the module, such as reconcile.plan.plan, and %(filename)s:%(lineno)d the
# line in it that the message comes from.
# %(asctime)s is written with DATE_FORMAT: to the second.
DATE_FORMAT = "%Y%m%d %H:%M:%S"
LOG_FORMAT = "[%(asctime)s] %(levelname)s %(name)s %(filename)s:%(lineno)d: %(message)s"


class Colour(StrEnum):
    """No PostgreSQL equivalent: a colour a terminal can show text in. Each value is
    the number that turns the colour on."""

    RED = "31"
    GREEN = "32"
    YELLOW = "33"


def coloured(text: str, colour: Colour) -> str:
    """Only for a terminal: written to a file or a pipe, the colour codes would end
    up in the saved output. Check isatty() of the stream first."""
    return f"\033[{colour}m{text}\033[0m"


class _WarningsInYellow(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        if record.levelno == logging.WARNING and sys.stderr.isatty():
            return coloured(line, Colour.YELLOW)
        return line


def setup_logging(config: Config) -> None:
    """Sends log messages to stderr: INFO and above, and also DEBUG for everything
    when config.debug is set, or for one step when its own setting is. On a terminal
    a warning is yellow. Call it once, when the program starts."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_WarningsInYellow(LOG_FORMAT, datefmt=DATE_FORMAT))
    logging.basicConfig(
        level=logging.DEBUG if config.debug else logging.INFO, handlers=[handler]
    )
    if config.debug_read:
        logging.getLogger("reconcile.read").setLevel(logging.DEBUG)
    if config.debug_plan:
        logging.getLogger("reconcile.plan").setLevel(logging.DEBUG)
    if config.debug_apply:
        logging.getLogger("reconcile.apply").setLevel(logging.DEBUG)
