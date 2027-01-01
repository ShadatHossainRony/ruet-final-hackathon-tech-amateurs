"""Log format for every process. No phone number may reach a log line."""

import logging
import re

_SEPARATOR = r"[\s().-]{0,2}"
# The city writes some phones with hidden digits, such as 01XXX-220871.
# \d also matches Bangla digits, but the fixed digits need both forms.
_PHONE = re.compile(
    rf"(?<!\d)(?:(?:(?:\+|[0০]{{2}}){_SEPARATOR})?[8৮]{_SEPARATOR}[8৮]{_SEPARATOR})?"
    rf"[0০]{_SEPARATOR}[1১](?:{_SEPARATOR}[\dXx]){{9}}(?!\d)"
)
_ESCAPED_BANGLA_DIGIT = re.compile(r"\\u09[eE]([6-9a-fA-F])")


def hide_phones(text: str) -> str:
    # JSON may contain Bangla digits as escapes such as \u09e7.
    text = _ESCAPED_BANGLA_DIGIT.sub(lambda m: chr(0x09E0 + int(m[1], 16)), text)
    return _PHONE.sub("[phone]", text)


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
