"""Log format for every process. No phone number and no row of a table may reach a log line."""

import logging
import re
from urllib.parse import unquote

from app.phones import replace_phones

# JSON may contain Bangla digits as escapes such as \u09e7.
_ESCAPED_BANGLA_DIGIT = re.compile(r"\\u09[eE]([6-9a-fA-F])")
# An address may contain digits, and what stands between them, as %E0%A7%A7 or %20.
_IN_AN_ADDRESS = re.compile(
    r"%(?:2[089b-f]|3\d|5f|e0%a7%a[6-9a-f]|c2%a0|e2%80%(?:8[b-f]|9[0-5]))", re.IGNORECASE
)
# PostgreSQL repeats the whole row there, and a row may have several lines.
_ROW_IN_AN_ERROR = re.compile(
    r"^([ |]*(?:DETAIL|CONTEXT):).*?"
    r"(?=^[ |]*(?:\[SQL|\(Background|The above exception|During handling|Traceback|\+-)|\Z)",
    re.MULTILINE | re.DOTALL,
)


def hide_phones(text: str) -> str:
    plain = _ESCAPED_BANGLA_DIGIT.sub(lambda m: chr(0x09E0 + int(m[1], 16)), text)
    plain = _IN_AN_ADDRESS.sub(lambda m: unquote(m[0]), plain)
    hidden = replace_phones(plain, "[phone]")
    return text if hidden == plain else hidden


def hide_rows(text: str) -> str:
    return _ROW_IN_AN_ERROR.sub(r"\1 [hidden]\n", text)


class PrivateFormatter(logging.Formatter):
    """Works on the finished line, so arguments and tracebacks are covered too."""

    def format(self, record: logging.LogRecord) -> str:
        return hide_phones(hide_rows(super().format(record)))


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
