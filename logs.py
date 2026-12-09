from __future__ import annotations
import logging
from config import Config

# %(name)s is the module, such as reconcile.plan, and %(filename)s:%(lineno)d the
# line in it that the message comes from.
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(filename)s:%(lineno)d: %(message)s"


def setup_logging(config: Config) -> None:
    """Sends log messages to stderr: INFO and above, and also DEBUG for everything
    when config.debug is set, or for one step when its own setting is. Call it once,
    when the program starts."""
    logging.basicConfig(
        level=logging.DEBUG if config.debug else logging.INFO, format=LOG_FORMAT
    )
    if config.debug_read:
        logging.getLogger("reconcile.read").setLevel(logging.DEBUG)
    if config.debug_plan:
        logging.getLogger("reconcile.plan").setLevel(logging.DEBUG)
    if config.debug_apply:
        logging.getLogger("reconcile.apply").setLevel(logging.DEBUG)
