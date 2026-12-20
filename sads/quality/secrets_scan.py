"""Built-in secret scanner, run on every task's changed files before review.

High-signal patterns only (provider key formats, private keys, credentials assigned
to literals). A line can be exempted with the comment ``sads:allow-secret`` when it is
a documented fake. Findings report the location and the kind, never the secret itself.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from sads.security.policy import is_secret_name

ALLOW_PRAGMA = "sads:allow-secret"
MAX_FILE_BYTES = 2_000_000

_PATTERN_SOURCES: list[tuple[str, str]] = [
    ("private key", r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----"),
    ("AWS access key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("GitHub token", r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b"),
    ("Slack token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    ("Google API key", r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    ("Anthropic API key", r"\bsk-ant-[A-Za-z0-9_\-]{20,}"),
    ("OpenAI API key", r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{32,}"),
    ("Stripe live key", r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b"),
    ("JSON web token", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
]
PATTERNS = [(kind, re.compile(source)) for kind, source in _PATTERN_SOURCES]
ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|secret|password|passwd|pwd|token|auth[_-]?token|access[_-]?key)"
    r"[\"']?\s*[:=]\s*[\"']([^\"'\s]{12,})[\"']"
)
# Values that are clearly not secrets: placeholders, templates, and SADS references.
PLACEHOLDER = re.compile(
    r"(?i)example|sample|dummy|changeme|placeholder|your[_-]|xxxx|\*\*\*|<[^>]*>"
    r"|\$\{|\{\{|redacted|test|^(?:env|secret)://"
)


@dataclass(frozen=True)
class SecretFinding:
    path: str
    line: int
    kind: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.kind}"


def entropy(text: str) -> float:
    counts = Counter(text)
    return -sum(n / len(text) * math.log2(n / len(text)) for n in counts.values())


def scan_text(text: str, path: str) -> list[SecretFinding]:
    findings: list[SecretFinding] = []
    for number, line in enumerate(text.splitlines(), 1):
        if ALLOW_PRAGMA in line:
            continue
        for kind, pattern in PATTERNS:
            if pattern.search(line):
                findings.append(SecretFinding(path, number, kind))
                break
        else:
            match = ASSIGNMENT.search(line)
            if match:
                value = match.group(2)
                if not PLACEHOLDER.search(value) and entropy(value) >= 3.5:
                    findings.append(SecretFinding(path, number, f"hard-coded {match.group(1)}"))
    return findings


def scan_files(root: Path, files: list[str]) -> list[SecretFinding]:
    findings: list[SecretFinding] = []
    for rel in files:
        file = root / rel
        if is_secret_name(file.name) and file.exists():
            findings.append(SecretFinding(rel, 0, "secret file committed"))
            continue
        try:
            if not file.is_file() or file.stat().st_size > MAX_FILE_BYTES:
                continue
            raw = file.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:8000]:  # binary
            continue
        findings.extend(scan_text(raw.decode("utf-8", errors="replace"), rel))
    return findings
