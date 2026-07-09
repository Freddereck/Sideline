"""Extract email template phrases from IL2CPP global-metadata.dat
by anchoring on known substrings (strings are densely packed, not null-terminated).
Build mail_intents.json for Sideline.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

META = Path(
    r"c:\Program Files (x86)\Steam\steamapps\common\Esports Manager 2026"
    r"\EsportsManager_Data\il2cpp_data\Metadata\global-metadata.dat"
)
OUT = Path(__file__).resolve().parents[1] / "em_assistant" / "data"
OUT.mkdir(parents=True, exist_ok=True)

# (needle_bytes_or_str, intent, lang)
ANCHORS: list[tuple[str, str]] = [
    # EN accept
    ("happy to accept the offer", "contract_accept"),
    ("fully satisfied", "contract_accept"),
    ("ready to finalize the agreement", "contract_accept"),
    ("accept the offer as it stands", "contract_accept"),
    ("I accept your offer", "contract_accept"),
    ("I accept the offer", "contract_accept"),
    # EN walkaway
    ("formally closing off these negotiations", "contract_walkaway"),
    ("ending negotiations", "contract_walkaway"),
    ("will not continue these negotiations", "contract_walkaway"),
    ("walking away from these negotiations", "contract_walkaway"),
    # EN sponsor
    ("stronger media presence", "sponsor_media_reject"),
    ("media presence and public reach", "sponsor_media_reject"),
    # EN transfer
    ("TransferAgreed", "transfer_agreed_key"),
    # RU accept
    ("полностью удовлетвор", "contract_accept"),
    ("рад принять", "contract_accept"),
    ("рада принять", "contract_accept"),
    ("готов принять", "contract_accept"),
    ("готова принять", "contract_accept"),
    ("принимаю предложение", "contract_accept"),
    ("принимаю его без", "contract_accept"),
    ("принять оффер как есть", "contract_accept"),
    ("принять предложение как есть", "contract_accept"),
    ("всё выглядит в порядке", "contract_accept"),
    ("все выглядит в порядке", "contract_accept"),
    # RU walkaway
    ("заканчиваю переговоры", "contract_walkaway"),
    ("закрываю переговоры", "contract_walkaway"),
    ("не буду продолжать переговоры", "contract_walkaway"),
    ("прекращаю переговоры", "contract_walkaway"),
    # RU sponsor
    ("медийным присутствием", "sponsor_media_reject"),
    ("присутствием в медиа", "sponsor_media_reject"),
    ("публичным охватом", "sponsor_media_reject"),
    # subjects / markers
    ("переговоры по контракту", "contract_negotiation"),
    ("переговоры по трансферу", "transfer_negotiation"),
]


def expand_snippet(data: bytes, idx: int, needle_len: int, radius: int = 180) -> str:
    start = max(0, idx - radius)
    end = min(len(data), idx + needle_len + radius)
    chunk = data[start:end]
    # Prefer UTF-8 decode of the window
    text = chunk.decode("utf-8", "replace")
    # Trim to printable-ish: drop replacement-heavy edges
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", text)
    return text.strip()


def split_templates(blob: str) -> list[str]:
    """Split densely packed templates into sentence-ish chunks."""
    # New template often starts with capital letter after lowercase end without space
    # e.g. "...stands.I am formally"
    parts = re.split(r"(?<=[.!?])(?=[A-ZА-ЯЁI])", blob)
    out: list[str] = []
    for p in parts:
        p = p.strip()
        if len(p) >= 20:
            out.append(p)
    return out or ([blob.strip()] if blob.strip() else [])


def normalize(s: str) -> str:
    s = s.lower().replace("ё", "е")
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\{[^}]+\}", " ", s)
    s = re.sub(r"[^\w\s\-.,!?а-яА-ЯёЁ]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def main() -> None:
    data = META.read_bytes()
    samples: dict[str, list[str]] = {}
    fingerprints: dict[str, str] = {}
    raw_hits: list[dict] = []

    for needle, intent in ANCHORS:
        nb = needle.encode("utf-8")
        start = 0
        count = 0
        while count < 30:
            idx = data.find(nb, start)
            if idx < 0:
                break
            snippet = expand_snippet(data, idx, len(nb))
            for piece in split_templates(snippet):
                n = normalize(piece)
                if len(n) < 12:
                    continue
                # fingerprint: needle itself + short context around needle in piece
                ni = n.find(normalize(needle))
                if ni >= 0:
                    fp = n[max(0, ni - 10) : ni + len(normalize(needle)) + 30].strip()
                else:
                    fp = n[:80]
                if len(fp) >= 12:
                    fingerprints[fp] = intent
                fingerprints[normalize(needle)] = intent
                samples.setdefault(intent, [])
                if piece not in samples[intent] and len(samples[intent]) < 25:
                    samples[intent].append(piece[:400])
                raw_hits.append({"intent": intent, "needle": needle, "at": idx, "piece": piece[:300]})
            start = idx + len(nb)
            count += 1

    # Deduplicate fingerprints preferring longer keys
    # Keep all; matcher will try longest first

    # Curated matcher needles for runtime (stable, short)
    runtime_needles: list[dict] = []
    for needle, intent in ANCHORS:
        if intent.endswith("_key"):
            continue
        runtime_needles.append({"needle": needle.lower().replace("ё", "е"), "intent": intent})

    out = {
        "source": str(META),
        "version": 1,
        "needles": runtime_needles,
        "fingerprints": fingerprints,
        "samples": samples,
        "hit_count": len(raw_hits),
    }
    path = OUT / "mail_intents.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", path)
    print("hits", len(raw_hits), "fingerprints", len(fingerprints))
    for intent, items in samples.items():
        print(f"=== {intent} ({len(items)}) ===")
        for s in items[:5]:
            print(" ", repr(s[:160]))


if __name__ == "__main__":
    main()
