"""PII and secret redaction (SPEC §10).

Regex detection plus checksum validation (Luhn for cards, Verhoeff for Aadhaar) to keep false
positives low on IT text full of numbers (error codes, amounts, ticket ids).

- User messages: everything detected is replaced by a token such as [REDACTED_EMAIL] BEFORE the
  message reaches guardrails, the LLM, history, tickets or logs. The user gets an alert.
- Answers: secrets and high-risk identifiers are redacted on the way out (emails/phones are
  left alone, since policy documents legitimately contain contact details such as HR's address).
- Documents: detections are reported to the admin as upload warnings (content is not changed).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Iterable

# --------------------------------------------------------------------------- categories

SECRET = "secret"
PERSONAL = "personal"


@dataclass(frozen=True)
class Kind:
    name: str           # token suffix, e.g. EMAIL -> [REDACTED_EMAIL]
    label: str          # human wording for alerts
    category: str       # SECRET | PERSONAL
    high_risk: bool     # also redacted in answers


KINDS = {k.name: k for k in [
    Kind("PRIVATE_KEY", "a private key", SECRET, True),
    Kind("API_KEY", "an API key or access token", SECRET, True),
    Kind("JWT", "an access token", SECRET, True),
    Kind("CONNECTION_STRING", "a connection string with a password", SECRET, True),
    Kind("PASSWORD", "a password", SECRET, True),
    Kind("CREDIT_CARD", "a card number", PERSONAL, True),
    Kind("AADHAAR", "an Aadhaar number", PERSONAL, True),
    Kind("PAN", "a PAN number", PERSONAL, True),
    Kind("SSN", "a social security number", PERSONAL, True),
    Kind("BANK_ACCOUNT", "a bank account number", PERSONAL, True),
    Kind("PASSPORT", "a passport number", PERSONAL, True),
    Kind("EMAIL", "an email address", PERSONAL, False),
    Kind("PHONE", "a phone number", PERSONAL, False),
]}
OUTPUT_KINDS = frozenset(k.name for k in KINDS.values() if k.high_risk)


@dataclass
class Entity:
    kind: str
    start: int
    end: int


# --------------------------------------------------------------------------- checksums

def luhn_valid(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


_V_D = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
        [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
        [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
        [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_V_P = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
        [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
        [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]


def verhoeff_valid(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _V_D[c][_V_P[i % 8][int(ch)]]
    return c == 0


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


# --------------------------------------------------------------------------- rules
# (kind, pattern, group to redact (0 = whole match), validator)

_Rule = tuple[str, re.Pattern, int, Callable[[str], bool] | None]

_RULES: list[_Rule] = [
    ("PRIVATE_KEY", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), 0, None),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), 0, None),
    ("API_KEY", re.compile(
        r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|gsk_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}"
        r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}"
        r"|AIza[0-9A-Za-z_-]{35}|glpat-[A-Za-z0-9_-]{20,})"), 0, None),
    ("CONNECTION_STRING", re.compile(
        r"\b[a-z][a-z0-9+.-]{1,20}://[^\s:/@]+:([^\s@/]+)@[^\s]+", re.I), 1, None),
    # "password: x", "pwd=x", "api key is x", "secret: x", "token = x"
    ("PASSWORD", re.compile(
        r"\b(?:password|passwd|pwd|passcode|pass\s*phrase|pin)\b\s*(?:is|=|:|was)\s*[\"']?([^\s\"',;]{3,})",
        re.I), 1, None),
    ("API_KEY", re.compile(
        r"\b(?:api[_ -]?key|secret(?:[_ -]?key)?|access[_ -]?token|auth[_ -]?token|client[_ -]?secret|token)\b"
        r"\s*(?:is|=|:)\s*[\"']?([A-Za-z0-9_\-./+=]{12,})", re.I), 1, None),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), 0, None),
    ("CREDIT_CARD", re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])"), 0,
     lambda m: 13 <= len(_digits(m)) <= 19 and luhn_valid(_digits(m))),
    ("AADHAAR", re.compile(r"(?<!\d)[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d)"), 0,
     lambda m: verhoeff_valid(_digits(m))),
    ("PAN", re.compile(r"\b[A-Z]{3}[PCHFATBLJG][A-Z]\d{4}[A-Z]\b"), 0, None),
    ("SSN", re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"), 0, None),
    ("BANK_ACCOUNT", re.compile(
        r"\b(?:a/?c|acct|account)(?:\s*(?:number|no\.?|num|#))?\s*[:#-]?\s*(\d{9,18})\b", re.I), 1, None),
    ("PASSPORT", re.compile(r"\bpassport(?:\s*(?:number|no\.?|#))?\s*[:#-]?\s*([A-Z][0-9]{7})\b", re.I), 1, None),
    # Indian mobiles (+91 optional) and international numbers written with a leading "+".
    ("PHONE", re.compile(
        r"(?<![\w+])(?:(?:\+|00)91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)"
        r"|(?<![\w+])\+(?!91)\d{1,3}[\s-]?\(?\d{1,4}\)?(?:[\s-]?\d{2,4}){2,4}(?!\d)"), 0, None),
]


# --------------------------------------------------------------------------- detection / redaction

def _priority(kind: str) -> int:
    return 0 if KINDS[kind].category == SECRET else 1


def detect(text: str, kinds: Iterable[str] | None = None) -> list[Entity]:
    """Non-overlapping detections, earliest first. On overlap a secret beats personal data
    (e.g. a connection string's password beats the email-looking "pass@host"), then longer wins."""
    wanted = set(kinds) if kinds is not None else None
    found: list[Entity] = []
    for kind, pattern, group, validator in _RULES:
        if wanted is not None and kind not in wanted:
            continue
        for m in pattern.finditer(text):
            start, end = m.span(group)
            if start < 0 or start == end:
                continue
            if validator and not validator(text[start:end]):
                continue
            found.append(Entity(kind, start, end))
    # Strongest first (secret, then longer), then keep each span that doesn't overlap a kept one.
    found.sort(key=lambda e: (_priority(e.kind), -(e.end - e.start), e.start))
    kept: list[Entity] = []
    for ent in found:
        if all(ent.end <= k.start or ent.start >= k.end for k in kept):
            kept.append(ent)
    return sorted(kept, key=lambda e: e.start)


@dataclass
class Redaction:
    text: str
    entities: list[Entity]

    @property
    def counts(self) -> dict[str, int]:
        return dict(Counter(e.kind for e in self.entities))

    @property
    def found(self) -> bool:
        return bool(self.entities)


def redact(text: str, kinds: Iterable[str] | None = None) -> Redaction:
    entities = detect(text, kinds)
    out, pos = [], 0
    for ent in entities:
        out.append(text[pos:ent.start])
        out.append(f"[REDACTED_{ent.kind}]")
        pos = ent.end
    out.append(text[pos:])
    return Redaction("".join(out), entities)


def _join(labels: list[str]) -> str:
    return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]


def user_alerts(redaction: Redaction) -> list[str]:
    """Messages shown to the user when their message contained secrets or personal data."""
    alerts = []
    kinds = list(dict.fromkeys(e.kind for e in redaction.entities))
    secrets = [KINDS[k].label for k in kinds if KINDS[k].category == SECRET]
    personal = [KINDS[k].label for k in kinds if KINDS[k].category == PERSONAL]
    if secrets:
        alerts.append(
            f"Your message contained {_join(secrets)}. Please never share passwords, keys, tokens or "
            "other credentials or configuration secrets in chat; IT will never ask for them. I removed "
            "it before processing. If it was real, change or revoke it now."
        )
    if personal:
        alerts.append(
            f"Your message contained {_join(personal)}. I removed it before processing. Please avoid "
            "sharing personal or financial details here."
        )
    return alerts


def summarize(redaction: Redaction) -> str:
    return ", ".join(f"{KINDS[k].label.split(' ', 1)[1]} x{n}" for k, n in redaction.counts.items())
