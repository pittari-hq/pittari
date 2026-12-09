"""Client-side secret, PII, and local-path scrubbing.

Runs locally before any trace leaves the developer's machine. Best-effort by nature,
so Pittari also runs a second deep anonymization pass server-side before generating
any partial buyer sample.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

_R_SECRET = "[REDACTED_SECRET]"
_R_EMAIL = "[REDACTED_EMAIL]"
_R_PATH = "/workspace"

_SECRET_PATTERNS: list[tuple[str, re.Pattern, str]] = [
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), _R_SECRET),
    ("anthropic_or_openai_key", re.compile(r"\bsk-(?:ant-|proj-|live-|test-|svcacct-)?[A-Za-z0-9_\-]{20,}"), _R_SECRET),
    ("xai_key", re.compile(r"\bxai-[A-Za-z0-9_\-]{20,}"), _R_SECRET),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), _R_SECRET),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}"), _R_SECRET),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}"), _R_SECRET),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), _R_SECRET),
    ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), _R_SECRET),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), _R_SECRET),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9]{30,}"), _R_SECRET),
    ("stripe_key", re.compile(r"\b(?:rk|sk|pk)_(?:live|test)_[A-Za-z0-9]{20,}"), _R_SECRET),
    ("npm_token", re.compile(r"\bnpm_[A-Za-z0-9]{30,}"), _R_SECRET),
    ("pypi_token", re.compile(r"\bpypi-[A-Za-z0-9_\-]{40,}"), _R_SECRET),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), _R_SECRET),
    ("bearer_token", re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._\-~+/]{20,}=*"), r"\1" + _R_SECRET),
    ("url_credentials", re.compile(r"(?i)(://[^/\s:@]+:)[^/\s@]+(@)"), r"\1" + _R_SECRET + r"\2"),
    (
        "kv_secret",
        re.compile(
            r"(?i)\b((?:api[_-]?key|secret[_-]?key|client[_-]?secret|access[_-]?token|auth[_-]?token|"
            r"refresh[_-]?token|private[_-]?key|database[_-]?url|db[_-]?password|password|passwd)"
            r"[\"']?\s*[:=]\s*[\"']?)([^\s\"'&,;]{8,})"
        ),
        r"\1" + _R_SECRET,
    ),
]

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_HOME_PATH_RE = re.compile(r"(?:/Users/[A-Za-z0-9._\-]+|/home/[A-Za-z0-9._\-]+|C:\\\\Users\\\\[A-Za-z0-9._\-]+)")


@dataclass
class RedactionStats:
    secrets_redacted: int = 0
    emails_redacted: int = 0
    paths_scrubbed: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "secrets_redacted": self.secrets_redacted,
            "emails_redacted": self.emails_redacted,
            "paths_scrubbed": self.paths_scrubbed,
        }


def redact_text(
    text: str | None,
    *,
    stats: RedactionStats | None = None,
    redact_secrets: bool = True,
    redact_emails: bool = True,
    redact_paths: bool = True,
) -> str | None:
    if not text:
        return text
    out = text
    if redact_secrets:
        for _name, pat, repl in _SECRET_PATTERNS:
            out, count = pat.subn(repl, out)
            if stats and count:
                stats.secrets_redacted += count
    if redact_emails:
        out, count = _EMAIL_RE.subn(_R_EMAIL, out)
        if stats and count:
            stats.emails_redacted += count
    if redact_paths:
        home = os.path.expanduser("~")
        if home and home != "~" and home in out:
            c = out.count(home)
            out = out.replace(home, _R_PATH)
            if stats:
                stats.paths_scrubbed += c
        out, count = _HOME_PATH_RE.subn(_R_PATH, out)
        if stats and count:
            stats.paths_scrubbed += count
    return out
