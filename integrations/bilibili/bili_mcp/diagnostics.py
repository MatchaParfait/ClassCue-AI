"""In-memory secret redaction without application-specific logging dependencies."""

import re
from threading import RLock

_LOCK = RLock()
_SECRETS: set[str] = set()


def register_secret(value: str | None) -> None:
    if value and value.strip():
        with _LOCK:
            _SECRETS.add(value.strip())


def redact_text(value: object) -> str:
    text = str(value)
    with _LOCK:
        for secret in sorted(_SECRETS, key=len, reverse=True):
            text = text.replace(secret, "[REDACTED]")
    return re.sub(
        r"(?i)((?:SESSDATA|buvid3|qrcode_key|refresh_token)\s*[=:]\s*)[^\s;&\"']+",
        r"\1[REDACTED]", text,
    )
