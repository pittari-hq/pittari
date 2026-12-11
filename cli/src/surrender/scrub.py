"""Remove secrets from session text before it leaves this computer.

This looks for credentials in shapes that can be recognised with little doubt:
vendor API keys and tokens, private key blocks, JSON web tokens, passwords inside
URLs, and values assigned to names like ``API_KEY`` or ``password``. Each one is
replaced with ``[REDACTED_SECRET]``.

It is a first pass, not a guarantee. A secret in a shape nothing here matches gets
through, which is why surrender.AI redacts again on its servers before a buyer sees
anything. The rules lean towards leaving code alone: ``API_KEY = os.environ["K"]``
names a secret without holding one, so it is kept as written.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

MARK = "[REDACTED_SECRET]"

# A value that stands in for a secret in docs and examples: "your-api-key", "changeme", "********".
_PLACEHOLDER = re.compile(
    r"^(?:your|my|the|some|example|sample|dummy|fake|test)[-_]?|password|passwd|changeme|change[-_]me|"
    r"placeholder|example|redacted|xxxx|\*\*\*"
)
_NOT_VALUES = {"true", "false", "null", "none", "undefined", "required", "optional", "string"}
_DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+;?")
_FILE = re.compile(r"\.(?:pem|key|json|ya?ml|env|txt|p12|pfx|crt|cer|jks)$", re.I)
# Keys in structured data. A password is taken at its word; the rest must also look generated.
_PASSWORD_KEY = re.compile(r"(?:pass(?:word|wd|phrase)?|pwd)$", re.I)
_SECRET_KEY = re.compile(r"(?:secret|api[_-]?key|apikey|access[_-]?key|private[_-]?key|token|credentials?)$", re.I)
# In text, `key` and `token` name plenty that is not a credential (`key="row-12"`, `page_token`,
# `device_token`, `PUBLIC_KEY`), so they count only with one of these in front.
_KEY_PREFIX = re.compile(r"(?:api|access|private|secret|signing|encryption|master|license|auth)[_-]?$", re.I)
_TOKEN_PREFIX = re.compile(r"(?:auth|access|refresh|api|bot|bearer|session|secret|oauth)[_-]?$", re.I)


def _mixed(s: str) -> bool:
    """True for text that mixes character classes, as random keys do and words do not."""
    return (any(c.islower() for c in s) + any(c.isupper() for c in s) + any(c.isdigit() for c in s)) >= 2


def _placeholder(s: str) -> bool:
    low = s.lower()
    if len(set(low)) <= 2 or low in _NOT_VALUES:
        return True
    return not any(c.isdigit() for c in low) and bool(_PLACEHOLDER.search(low))


def _literal(s: str) -> bool:
    """True when an assigned value is a literal, not code that reads the secret from elsewhere."""
    s = s.rstrip(";,")
    if len(s) < 6 or s.startswith(MARK[:9]) or s[0] in "$<{%":
        return False
    if any(c in s for c in "([{"):
        return False
    return not _DOTTED.fullmatch(s)


def _password(s: str) -> bool:
    """A value given to a name like `password`: anything literal that is not a stand-in."""
    return _literal(s) and not _placeholder(s.rstrip(";,"))


def _generated(s: str) -> bool:
    """A value given to a name like `api_key` or `token`, when it looks made by a machine.

    These names hold plenty that is not secret (`TOKEN_URL`, `secret: "client_secret"`,
    a path to a key file), so the value has to mix letters with digits and be long enough.
    """
    s = s.rstrip(";,")
    if len(s) < 12 or not _literal(s) or "://" in s or s[0] in "/.~" or _FILE.search(s):
        return False
    return any(c.isdigit() for c in s) and any(c.isalpha() for c in s) and not _placeholder(s)


@dataclass(frozen=True)
class _Rule:
    name: str
    hints: tuple[str, ...]  # the pattern runs only on text holding one of these
    pattern: re.Pattern
    group: int = 0  # the group that holds the secret
    check: Callable[[re.Match], bool] | None = None
    any_case: bool = False  # hints are lower case and matched against lower-cased text
    # Lower-case words the pattern starts with. When set, the pattern is tried only where
    # one of them occurs, which is far quicker than trying it at every character.
    anchors: tuple[str, ...] = ()


def _rule(name: str, hints: tuple[str, ...], pattern: str, group: int = 0, check=None, **more) -> _Rule:
    return _Rule(name, hints, re.compile(pattern), group, check, **more)


def _is_mixed(m: re.Match) -> bool:
    return _mixed(m.group(0))


def _url_password(m: re.Match) -> bool:
    user, password = m.group(1)[3:-1], m.group(2)
    # `postgres:postgres@` and `user:password@` are defaults and examples, not secrets.
    return password != user and not _placeholder(password)


def _flag_value(m: re.Match) -> bool:
    return (_password if m.group(2).lower().startswith("pass") else _generated)(m.group(4))


def _env_value(m: re.Match) -> bool:
    if "PUBLIC" in m.group(1) or "PUBLISHABLE" in m.group(1):  # meant to be shared
        return False
    return (_password if m.group(2).startswith(("PASS", "PWD")) else _generated)(m.group(4))


def _quoted_value(m: re.Match) -> bool:
    word, value = m.group(1).lower(), m.group(3)
    if value[0] in "$<{%" or value.startswith(MARK[:9]):
        return False
    if word.startswith(("pass", "pwd")):
        before = m.string[max(0, m.start() - 5) : m.start()].lower()
        # compass, bypass, surpass, overpass, underpass
        if word == "pass" and before.endswith(("com", "by", "sur", "over", "under", "tres")):
            return False
        return not _placeholder(value)
    before = m.string[max(0, m.start() - 12) : m.start()]
    if word == "key" and not _KEY_PREFIX.search(before):
        return False
    if word == "token" and not _TOKEN_PREFIX.search(before):
        return False
    return _generated(value)


# A key may follow a letter only when that letter is the `n`, `r` or `t` of an escaped line break.
_START = r"(?:(?<![A-Za-z0-9_-])|(?<=\\[nrt]))"
# What may follow a name in an env file: nothing, or which copy of the secret this is.
_ENV_TAIL = r"(?:_(?:BASE|BASE64|B64|V?\d+|PROD|PRODUCTION|DEV|STAGING|TEST|LIVE|LOCAL))?"

_RULES: tuple[_Rule, ...] = (
    _rule(
        "private_key",
        ("PRIVATE KEY-----",),
        r"-----BEGIN ([A-Z0-9 ]*)PRIVATE KEY-----(?:[\s\S]*?-----END \1PRIVATE KEY-----|[A-Za-z0-9+/=\s\\]+)",
    ),
    _rule("ai_provider_key", ("sk-",), _START + r"sk-(?:ant-|proj-|svcacct-|admin-|or-v1-)?[A-Za-z0-9_-]{20,}", check=_is_mixed),
    _rule("ai_provider_key", ("xai-", "gsk_", "pplx-", "r8_"), _START + r"(?:xai-|gsk_|pplx-|r8_)[A-Za-z0-9_-]{24,}", check=_is_mixed),
    _rule("github_token", ("ghp_", "gho_", "ghu_", "ghs_", "ghr_"), _START + r"gh[pousr]_[A-Za-z0-9]{36,}"),
    _rule("github_token", ("github_pat_",), _START + r"github_pat_[A-Za-z0-9_]{40,}"),
    _rule("gitlab_token", ("glpat-",), _START + r"glpat-[A-Za-z0-9_-]{20,}"),
    _rule("aws_access_key", ("AKIA", "ASIA"), r"(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])"),
    _rule(
        "aws_secret_key",
        ("aws_secret_access_key", "aws_session_token"),
        r"(?i)(aws_(?:secret_access_key|session_token)\\?[\"']?\s*[=:]\s*\\?[\"']?)([A-Za-z0-9/+=]{20,})",
        group=2,
        any_case=True,
    ),
    _rule("slack_token", ("xox",), _START + r"xox[abposr]-[A-Za-z0-9-]{10,}"),
    _rule("slack_webhook", ("hooks.slack.com/services/",), r"(hooks\.slack\.com/services/)([A-Za-z0-9/]{20,})", group=2),
    _rule("google_api_key", ("AIza",), r"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9_-])"),
    _rule("huggingface_token", ("hf_",), _START + r"hf_[A-Za-z0-9]{30,}", check=_is_mixed),
    _rule(
        "stripe_key",
        ("sk_live_", "sk_test_", "rk_live_", "rk_test_", "whsec_"),
        _START + r"(?:[sr]k_(?:live|test)_|whsec_)[A-Za-z0-9]{20,}",
    ),
    _rule("npm_token", ("npm_",), _START + r"npm_[A-Za-z0-9]{36}(?![A-Za-z0-9])"),
    _rule("pypi_token", ("pypi-",), _START + r"pypi-[A-Za-z0-9_-]{40,}"),
    _rule("sendgrid_key", ("SG.",), r"(?<![A-Za-z0-9_-])SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{30,}"),
    _rule(
        "service_token",
        ("dop_v1_", "lin_api_", "ntn_", "shpat_", "tvly-", "dapi"),
        _START + r"(?:dop_v1_[a-f0-9]{64}|lin_api_[A-Za-z0-9]{32,}|ntn_[A-Za-z0-9]{40,}|shpat_[a-f0-9]{32}|tvly-[A-Za-z0-9_-]{24,}|dapi[a-f0-9]{32})",
    ),
    _rule("telegram_token", (":AA",), r"(?<!\d)\d{8,10}:AA[A-Za-z0-9_-]{33}(?![A-Za-z0-9_-])"),
    _rule("jwt", ("eyJ",), r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    _rule(
        "auth_header",
        ("authorization",),
        r"(?i)(authorization\\?[\"']?\s*[:=]\s*\\?[\"']?(?:bearer|basic|token)\s+)([A-Za-z0-9._~+/-]{16,}=*)",
        group=2,
        any_case=True,
    ),
    _rule(
        "auth_header",
        ("earer ",),
        r"((?<![A-Za-z])[Bb]earer\s+)([A-Za-z0-9._~+/-]{20,}=*)",
        group=2,
        check=lambda m: _mixed(m.group(2)),
    ),
    _rule("url_password", ("://",), r"(://[^/\s:@\\\"']+:)([^/\s@\\\"'$<{]{3,})(?=@[A-Za-z0-9\[])", group=2, check=_url_password),
    _rule(
        "command_flag",
        ("--",),
        r"(?i)(--(password|passwd|token|secret|api-key|apikey|access-token|auth-token|client-secret)([= ]\\?[\"']?))([^\s\"'\\]{6,})",
        group=4,
        check=_flag_value,
    ),
    # FOO_API_KEY=value, as in a .env file or in front of a command.
    _rule(
        "env_value",
        ("SECRET", "TOKEN", "PASS", "PWD", "KEY", "CREDENTIAL"),
        _START
        + r"((?:[A-Z][A-Z0-9_]*)?(PASSWORD|PASSWD|PASSPHRASE|(?<![A-Z0-9])PASS|PWD|SECRET|TOKEN|API_?KEY|_KEY|CREDENTIALS?)"
        + _ENV_TAIL
        + r"(=\\?[\"']?))([^\s\"'`\\]{6,})",
        group=4,
        check=_env_value,
    ),
    # password: "value" or "apiKey": "value", in any language or config format.
    _rule(
        "quoted_value",
        ("pass", "pwd", "secret", "key", "token", "credential"),
        r"(?i)(pass(?:word|wd|phrase)?|pwd|secret|key|token|credentials?)\\?[\"']?\s*[:=]\s*(\\?[\"'])([^\s\"'\\]{6,})(?=\2)",
        group=3,
        check=_quoted_value,
        any_case=True,
        anchors=("pass", "pwd", "secret", "key", "token", "credential"),
    ),
)


def _matches(rule: _Rule, text: str, lower: str) -> list[re.Match]:
    """Every place an anchored rule matches, in order."""
    if len(lower) != len(text):  # a letter whose lower case is longer: positions no longer line up
        return list(rule.pattern.finditer(text))
    by_start: dict[int, re.Match] = {}
    match = rule.pattern.match
    for word in rule.anchors:
        at = lower.find(word)
        while at != -1:
            if at not in by_start:
                m = match(text, at)
                if m:
                    by_start[at] = m
            at = lower.find(word, at + 1)
    return [by_start[k] for k in sorted(by_start)]


def clean_text(text: str, found: dict[str, int] | None = None, seen: set[int] | None = None) -> str:
    """Return `text` with every recognised secret replaced.

    `found` counts replacements by kind. `seen` collects a hash of each secret, so the
    same key pasted fifty times can be reported as one secret.
    """
    if len(text) < 12:
        return text
    lower: str | None = None
    for rule in _RULES:
        if rule.any_case:
            if lower is None:
                lower = text.lower()
            hay = lower
        else:
            hay = text
        for hint in rule.hints:
            if hint in hay:
                break
        else:
            continue
        group, check = rule.group, rule.check
        if rule.anchors:
            pieces: list[str] = []
            end = hits = 0
            for m in _matches(rule, text, hay):
                if m.start() < end or (check and not check(m)):
                    continue
                pieces += (text[end : m.start(group)], MARK)
                end = m.end(group)
                hits += 1
                if seen is not None:
                    seen.add(hash(m.group(group)))
            if hits:
                text = "".join(pieces) + text[end:]
        else:
            hits = 0

            def swap(m: re.Match) -> str:
                nonlocal hits
                if check and not check(m):
                    return m.group(0)
                hits += 1
                if seen is not None:
                    seen.add(hash(m.group(group)))
                whole = m.group(0)
                return whole[: m.start(group) - m.start()] + MARK + whole[m.end(group) - m.start() :]

            text = rule.pattern.sub(swap, text)
        if hits:
            lower = None
            if found is not None:
                found[rule.name] = found.get(rule.name, 0) + hits
    return text


def _walk(value: Any, found: dict[str, int], seen: set[int] | None) -> Any:
    if isinstance(value, str):
        return clean_text(value, found, seen)
    if isinstance(value, list):
        return [_walk(v, found, seen) for v in value]
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if isinstance(v, str) and isinstance(k, str) and " " not in v and (
                (_PASSWORD_KEY.search(k) and _password(v)) or (_SECRET_KEY.search(k) and _generated(v))
            ):
                out[k] = MARK
                found["named_value"] = found.get("named_value", 0) + 1
                if seen is not None:
                    seen.add(hash(v))
            else:
                out[k] = _walk(v, found, seen)
        return out
    return value


def clean(value: Any, found: dict[str, int] | None = None, seen: set[int] | None = None) -> Any:
    """Clean a field that may be text, structured data, or structured data written out as JSON.

    Tool input is often JSON, where a file's line breaks are written as ``\\n``. Read
    as plain text those lines run together and a `.env` file no longer looks like one,
    so JSON is cleaned value by value and written back only if something changed.
    """
    counts: dict[str, int] = {}
    if isinstance(value, str):
        out: Any = None
        if value[:1] in "{[" and "\\" in value:
            try:
                parsed = json.loads(value)
            except ValueError:
                parsed = None
            if isinstance(parsed, (dict, list)):
                cleaned = _walk(parsed, counts, seen)
                out = json.dumps(cleaned, ensure_ascii=False) if counts else value
        if out is None:
            out = clean_text(value, counts, seen)
    elif isinstance(value, (dict, list)):
        out = _walk(value, counts, seen)
    else:
        return value
    if found is not None:
        for name, n in counts.items():
            found[name] = found.get(name, 0) + n
    return out
