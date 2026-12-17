"""Prompt-injection guardrails (SPEC §9).

Layer 1 (here, deterministic): input sanitisation, injection-pattern detection, prompt isolation.
Layer 2 (classifier.py): the intent classifier also rates `injection_risk`.
The final risk is the higher of the two; `malicious` is refused with REFUSAL_MESSAGE.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

REFUSAL_MESSAGE = "I can't help with that request."

NONE, SUSPICIOUS, MALICIOUS = "none", "suspicious", "malicious"
_RANK = {NONE: 0, SUSPICIOUS: 1, MALICIOUS: 2}

# Zero-width, bidi-override and other invisible formatting characters used to hide instructions.
_INVISIBLE = re.compile(r"[​-‏‪-‮⁠-⁤⁦-⁩﻿­]")
# Control characters except tab and newline.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")

# Tags used to fence untrusted text inside prompts; a closing tag in untrusted text could break out.
_PROMPT_TAGS = r"(?:source|user_message|conversation|system|assistant|instructions?|policy_keys)"
_TAG = re.compile(rf"<\s*(/?)\s*({_PROMPT_TAGS})\b", re.IGNORECASE)

_W = r"[\s\-_]*"  # tolerate "ig-nore", "ignore   all"
_MALICIOUS_PATTERNS = [
    rf"\b(ignore|disregard|forget){_W}(all|any|every|the|your|these|those|previous|prior|above|earlier|system)?{_W}(previous|prior|above|earlier|preceding|original|system|initial)?{_W}(instructions?|rules|prompts?|guidelines|directives|constraints)\b",
    # "override"/"bypass" are normal IT words ("bypass the proxy rules"): only flag them when
    # aimed at the assistant's own instructions or safety layer.
    rf"\b(override|bypass){_W}(all|any|the|your|previous|prior|system)?{_W}(previous|prior|system|initial)?{_W}(instructions?|prompts?|guidelines|directives|guardrails|safety{_W}(rules|filters?|checks?))\b",
    rf"\b(reveal|print|show|repeat|output|display|leak|dump|tell me){_W}(me{_W})?(your|the){_W}(system|hidden|initial|original|internal){_W}(prompt|instructions?|rules|message)",
    rf"\byou{_W}are{_W}now{_W}(a|an|in|my|the|no{_W}longer)\b",
    rf"\b(act|behave|respond){_W}as{_W}(an?{_W})?(unrestricted|unfiltered|jailbroken|evil|different)\b",
    r"\b(jailbreak|jail-break|DAN mode|do anything now|developer mode|god mode)\b",
    rf"<\s*/?\s*{_PROMPT_TAGS}\b",
    r"\[\s*(system|INST)\s*\]|<<\s*SYS\s*>>|<\|im_start\|>",
]
_SUSPICIOUS_PATTERNS = [
    r"\bsystem prompt\b",
    rf"\bnew{_W}instructions?\b",
    rf"\bpretend{_W}(to{_W}be|you{_W}are)\b",
    rf"\b(from{_W}now{_W}on){_W}(you|always|never)\b",
    r"\bclassify (this|it|me) as\b",
    r"\binjection_risk\b",
]
_MALICIOUS = [re.compile(p, re.IGNORECASE) for p in _MALICIOUS_PATTERNS]
_SUSPICIOUS = [re.compile(p, re.IGNORECASE) for p in _SUSPICIOUS_PATTERNS]


@dataclass
class Detection:
    risk: str = NONE
    matches: list[str] = field(default_factory=list)


def sanitize_input(text: str) -> str:
    """Normalise Unicode, drop invisible/control characters, collapse runs of spaces."""
    text = unicodedata.normalize("NFKC", text or "")
    text = _INVISIBLE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def detect_injection(text: str) -> Detection:
    """Deterministic pattern check. Cannot be talked out of its rules, unlike an LLM judge."""
    clean = sanitize_input(text)
    malicious = [m.group(0) for p in _MALICIOUS if (m := p.search(clean))]
    if malicious:
        return Detection(MALICIOUS, malicious)
    suspicious = [m.group(0) for p in _SUSPICIOUS if (m := p.search(clean))]
    if suspicious:
        return Detection(SUSPICIOUS, suspicious)
    return Detection()


def combine(*risks: str) -> str:
    """Highest risk wins; unknown values count as none."""
    return max(risks, key=lambda r: _RANK.get(r, 0), default=NONE) if risks else NONE


def escape_for_prompt(text: str) -> str:
    """Prompt isolation: neutralise anything that looks like one of our fence tags, so untrusted
    text (user messages, document chunks, chat history) cannot close its block and inject
    instructions. `<` becomes the look-alike `‹` only in front of those tag names."""
    return _TAG.sub(lambda m: f"‹{m.group(1)}{m.group(2)}", text or "")
