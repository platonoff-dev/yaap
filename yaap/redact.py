"""One boundary for payloads, including durable inboxes and full-text indexes."""

import re
from typing import Any

MASK = "[REDACTED]"
FIELD = re.compile(
    r"(?i)(?:^|[-_])(?:authorization|proxy-authorization|cookie|set-cookie|password|passwd|"
    r"api[-_]?key|secret|private[-_]?key|(?:access|refresh|id|auth|bearer)?[-_]?token)$"
)
PATTERNS = [
    (
        re.compile(
            r"-----BEGIN [\w ]*PRIVATE KEY-----[\s\S]*?(?:-----END [\w ]*PRIVATE KEY-----|\Z)"
        ),
        "",
    ),
    (re.compile(r"(?i)\b(?:Bearer|Basic)\s+[^\s,;'\"\]}]+"), ""),
    (re.compile(r"(?i)(https?://)[^/\s@]+@"), r"\1"),
    (
        re.compile(
            r"(?i)(\b[\w-]*(?:token|secret|password|passwd|api[-_]?key|authorization|cookie)"
            r"[\"']?\s*[:=]\s*)(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s,;&}\]]+)"
        ),
        r"\1",
    ),
    (
        re.compile(
            r"\b(?:sk-(?:ant-|proj-)?|gh[pousr]_|github_pat_|xox[baprs]-|AIza|AKIA|"
            r"ya29\.)[A-Za-z0-9_.-]{8,}|\beyJ[\w-]+\.[\w-]+\.[\w-]+"
        ),
        "",
    ),
]


class Redactor:
    def __init__(self, secrets=()):
        self.secrets = sorted({s for s in secrets if s}, key=len, reverse=True)

    def text(self, value: str) -> str:
        for secret in self.secrets:
            value = value.replace(secret, MASK)
        for pattern, prefix in PATTERNS:
            value = pattern.sub(prefix + MASK, value)
        return value

    def __call__(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {
                self.text(key): MASK if FIELD.search(key) else self(item)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [self(item) for item in value]
        return value
