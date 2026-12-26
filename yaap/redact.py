"""Sanitize before any write, including durable inboxes and full-text indexes."""

import re
from typing import Any

MASK = "[REDACTED]"
FIELD = re.compile(
    r"(?i)(?:^|[-_])(?:authorization|proxy-authorization|cookie|set-cookie|password|passwd|"
    r"api[-_]?key|secret|private[-_]?key|(?:access|refresh|id|auth|bearer)?[-_]?token|"
    r"client[-_]?secret|x-amz-signature|x-goog-signature)$"
)
OPTION = re.compile(r"(?i)^--(?:password|passwd|(?:api-?)?key|(?:access-?)?token|secret)$")
# The first capture, where present, is the non-sensitive prefix to preserve.
PATTERNS = [
    re.compile(r"-----BEGIN [\w ]*PRIVATE KEY-----[\s\S]*?(?:-----END [\w ]*PRIVATE KEY-----|\Z)"),
    re.compile(
        r"(?im)(\b(?:set-cookie|cookie|authorization|proxy-authorization)\s*:[ \t]*)[^\r\n]+"
    ),
    re.compile(r"(?i)\b(?:Bearer|Basic)\s+[^\s,;'\"\]}]+"),
    re.compile(r"(?i)(\b[a-z][a-z0-9+.\-]*://)[^/\s@]+@"),
    re.compile(
        r"(?i)(\b[\w-]{0,80}(?:token|secret|password|passwd|api[-_]?key|authorization|cookie|"
        r"x-amz-signature|x-goog-signature)[\"']?\s*[:=]\s*|"
        r"--(?:password|passwd|api-?key|(?:access-?)?token|secret)\s+)"
        r"(?:\[REDACTED\]|\"[^\"\n]*\"|'[^'\n]*'|[^\s,;&}\]]+)"
    ),
    re.compile(
        r"\b(?:sk-(?:ant-|proj-)?|gh[pousr]_|github_pat_|xox[baprs]-|AIza|AKIA|"
        r"ya29\.)[A-Za-z0-9_.-]{8,}|\beyJ[\w-]+\.[\w-]+\.[\w-]+"
    ),
]


class Redactor:
    def __init__(self, secrets=()):
        self.secrets = sorted({s for s in secrets if s}, key=len, reverse=True)
        self.patterns = [re.compile(re.escape(s)) for s in self.secrets] + PATTERNS

    def fragments(self, parts: list[str]) -> list[str]:
        """Match across chunk boundaries while retaining the original event envelopes."""
        value = "".join(parts)
        spans = sorted(
            (match.end(1) if match.lastindex else match.start(), match.end())
            for pattern in self.patterns
            for match in pattern.finditer(value)
        )
        if not spans:
            return parts
        clean = []
        cursor = index = 0
        for part in parts:
            end = cursor + len(part)
            chunks = []
            while index < len(spans) and spans[index][0] < end:
                lo, hi = spans[index]
                if hi > cursor:
                    chunks.extend([value[cursor : max(cursor, lo)], MASK])
                    cursor = min(hi, end)
                if hi > end:
                    break
                index += 1
            chunks.append(value[cursor:end])
            clean.append("".join(chunks))
            cursor = end
        return clean

    def text(self, value: str) -> str:
        return self.fragments([value])[0]

    def __call__(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {
                self.text(key): MASK if FIELD.search(key) else self(item)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [
                MASK
                if i and isinstance(value[i - 1], str) and OPTION.fullmatch(value[i - 1])
                else self(item)
                for i, item in enumerate(value)
            ]
        return value


class DeltaBuffer:
    """Hold a partial ACP line until a delimiter, protocol boundary or turn end."""

    def __init__(self):
        self.events: list[dict] = []
        self.size = 0

    def append(self, args: dict) -> bool:
        packet = args["data"].get("packet", {})
        content = packet.get("params", {}).get("update", {}).get("content", {})
        if not isinstance(content, dict) or not isinstance(content.get("text"), str):
            return False
        self.events.append(args)
        self.size += len(content["text"])
        return True

    def flush(self, scrub: Redactor):
        events = self.events
        self.events = []
        self.size = 0
        content = [e["data"]["packet"]["params"]["update"]["content"] for e in events]
        for item, text in zip(
            content, scrub.fragments([part["text"] for part in content]), strict=True
        ):
            item["text"] = text
        return events
