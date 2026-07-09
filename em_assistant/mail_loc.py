"""Match inbox mail text against game-derived localization fingerprints.

Source: IL2CPP ``global-metadata.dat`` (EmailsDataBase* string literals).
Addressables Unity Localization tables only cover UI labels, not mail bodies.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).resolve().parent / "data" / "mail_intents.json"

# Reject / counter phrases that share stems with accept templates.
_ACCEPT_NEGATIONS = (
    "не полностью удовлетвор",
    "условия не полностью",
    "не удовлетвор",
    "не готов принять",
    "не готова принять",
    "еще не готов принять",
    "ещё не готов принять",
    "не могу принять",
    "хотя я не могу принять",
    "отклоняю",
    "отказываюсь",
)


def _normalize(text: str) -> str:
    s = (text or "").lower().replace("ё", "е")
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


@lru_cache(maxsize=1)
def _load() -> dict:
    if not _DATA.exists():
        return {"needles": []}
    try:
        return json.loads(_DATA.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"needles": []}


def match_mail_intent(subject: str = "", body: str = "") -> str | None:
    """Return first matching intent id, or None.

    Longer needles win. ``contract_accept`` is suppressed when a negation
    stem is present (e.g. «условия не полностью удовлетворительны»).
    """
    blob = _normalize(f"{subject}\n{body}")
    if not blob:
        return None
    needles = _load().get("needles") or []
    ranked = sorted(needles, key=lambda x: len(x.get("needle") or ""), reverse=True)
    for row in ranked:
        needle = (row.get("needle") or "").lower().replace("ё", "е")
        intent = row.get("intent")
        if not needle or not intent or needle not in blob:
            continue
        if intent == "contract_accept" and any(n in blob for n in _ACCEPT_NEGATIONS):
            # Allow accept only if a strong positive phrase still matches
            # and negation is a different clause — prefer walkaway/other first.
            strong = (
                "рад принять оффер как есть",
                "рада принять оффер как есть",
                "рад подтвердить принятие",
                "рада подтвердить принятие",
                "happy to accept the offer as it stands",
                "completely satisfied with the contract",
                "готов финализировать соглашение",
                "готова финализировать соглашение",
                "без каких-либо оговорок",
            )
            if not any(s in blob for s in strong):
                continue
        return str(intent)
    return None


def has_intent(subject: str, body: str, *intents: str) -> bool:
    hit = match_mail_intent(subject, body)
    return hit in intents if hit else False
