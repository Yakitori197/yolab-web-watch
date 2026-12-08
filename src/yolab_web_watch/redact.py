"""Keep notification credentials out of logs, errors and reports."""

from __future__ import annotations

import logging
import re

MASK = "***"
_MIN_SECRET_LEN = 6

# Discord webhook URLs carry their token in the path; mask the shape even if the
# exact value was never registered (e.g. it came back inside an error message).
_DISCORD_RE = re.compile(
    r"(https?://(?:[a-z]+\.)?discord(?:app)?\.com/api/webhooks/)[^\s\"'<>]+", re.IGNORECASE
)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)


class Redactor:
    def __init__(self) -> None:
        self._secrets: set[str] = set()

    def add(self, secret: str | None) -> None:
        if secret and len(secret) >= _MIN_SECRET_LEN:
            self._secrets.add(secret)

    def __call__(self, text: str) -> str:
        for secret in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(secret, MASK)
        text = _DISCORD_RE.sub(lambda m: m.group(1) + MASK, text)
        return _BEARER_RE.sub(lambda m: m.group(1) + MASK, text)


REDACTOR = Redactor()


class RedactingFilter(logging.Filter):
    """Rewrites every record so secrets never reach a handler."""

    def __init__(self, redactor: Redactor = REDACTOR) -> None:
        super().__init__()
        self._redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if record.exc_info:
            formatter = logging.Formatter()
            message = message + "\n" + formatter.formatException(record.exc_info)
            record.exc_info = None
            record.exc_text = None
        record.msg = self._redactor(message)
        record.args = None
        return True
