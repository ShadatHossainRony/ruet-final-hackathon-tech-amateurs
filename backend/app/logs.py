"""Log format for every process. No phone number may reach a log line."""

import logging
import re

from app.phones import replace_phones

_ESCAPED_BANGLA_DIGIT = re.compile(r"\\u09[eE]([6-9a-fA-F])")


def hide_phones(text: str) -> str:
    # JSON may contain Bangla digits as escapes such as \u09e7.
    text = _ESCAPED_BANGLA_DIGIT.sub(lambda m: chr(0x09E0 + int(m[1], 16)), text)
    return replace_phones(text, "[phone]")


class PrivateFormatter(logging.Formatter):
    """Works on the finished line, so arguments and tracebacks are covered too."""

    def format(self, record: logging.LogRecord) -> str:
        return hide_phones(super().format(record))


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(PrivateFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # Uvicorn brings its own handlers, which would skip our formatter.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    # It writes a line for every request to the city. We record those in the case.
    logging.getLogger("httpx").setLevel(logging.WARNING)
