from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(r"c:\Program Files (x86)\Steam\steamapps\common\Esports Manager 2026")
ASSETS = ROOT / "EsportsManager_Data" / "resources.assets"
OUT = Path(__file__).resolve().parents[1] / "em_assistant" / "data"
OUT.mkdir(parents=True, exist_ok=True)

data = ASSETS.read_bytes()
print("assets", len(data))

# Collect long UTF-8 strings (mail bodies are multi-sentence)
utf8_re = re.compile(rb"(?:[\x09\x0a\x0d\x20-\x7e]|[\xc2-\xf4][\x80-\xbf]+){40,}")
candidates: list[tuple[int, str]] = []
for m in utf8_re.finditer(data):
    try:
        s = m.group().decode("utf-8")
    except UnicodeDecodeError:
        continue
    # skip obvious noise
    if s.count("/") > 20 or s.startswith("m_") or "UnityEngine" in s:
        continue
    candidates.append((m.start(), s))

print("utf8 candidates", len(candidates))

needles = (
    "accept",
    "contract",
    "transfer",
    "sponsor",
    "negotiat",
    "satisfied",
    "media presence",
    "Dear ",
    "Sincerely",
    "offer",
    "application",
    "cooperation",
    "rounds",
    "salary",
    "fee",
    "tournament",
    "qualification",
    "scout",
    "mail",
)
mailish = []
for off, s in candidates:
    low = s.lower()
    score = sum(1 for n in needles if n in low)
    if score >= 2 or any(
        x in low
        for x in (
            "media presence",
            "happy to accept",
            "satisfied with the contract",
            "transfer negotiations",
            "contract negotiations",
            "sponsorship cooperation",
            "ending negotiations",
            "too far apart",
        )
    ):
        mailish.append({"offset": off, "score": score, "text": s})

mailish.sort(key=lambda x: (-x["score"], x["offset"]))
print("mailish", len(mailish))
for row in mailish[:80]:
    t = row["text"].replace("\r", "\\r").replace("\n", " | ")
    print(f"[{row['score']}] {row['offset']}: {t[:220]}")

# Also search RU utf-8 phrases from known mails
ru_needles = [
    "полностью удовлетвор",
    "рад принять",
    "медийным присутствием",
    "переговоры по контракту",
    "переговоры по трансферу",
    "Предложение спонсорского",
    "заканчиваю переговоры",
    "позиции по контракту слишком далеки",
    "в нашу организацию",
    "С уважением",
]
print("--- RU hits ---")
for n in ru_needles:
    b = n.encode("utf-8")
    idx = data.find(b)
    print(n, idx)
    if idx >= 0:
        # expand to nearby printable run
        start = idx
        while start > 0 and data[start - 1] >= 0x09:
            start -= 1
            if idx - start > 500:
                break
        end = idx + len(b)
        while end < len(data) and data[end] >= 0x09 and end - idx < 800:
            end += 1
        try:
            print(" ", data[start:end].decode("utf-8", "replace")[:300])
        except Exception:
            pass

(OUT / "_mailish_raw.json").write_text(
    json.dumps(mailish[:300], ensure_ascii=False, indent=2), encoding="utf-8"
)
print("wrote", OUT / "_mailish_raw.json")
