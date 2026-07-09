from __future__ import annotations

import json
import re
from pathlib import Path

import UnityPy

ROOT = Path(r"c:\Program Files (x86)\Steam\steamapps\common\Esports Manager 2026")
ASSETS = ROOT / "EsportsManager_Data" / "resources.assets"
OUT = Path(__file__).resolve().parents[1] / "em_assistant" / "data"
OUT.mkdir(parents=True, exist_ok=True)

env = UnityPy.load(str(ASSETS))
unique: dict[str, str] = {}
for obj in env.objects:
    if obj.type.name != "TextAsset":
        continue
    d = obj.read()
    name = getattr(d, "m_Name", "") or ""
    script = getattr(d, "m_Script", None)
    if script is None:
        continue
    if isinstance(script, bytes):
        try:
            text = script.decode("utf-8")
        except UnicodeDecodeError:
            text = script.decode("utf-8", "replace")
    else:
        text = str(script)
    # keep first occurrence / longest
    if name not in unique or len(text) > len(unique[name]):
        unique[name] = text

print("unique textassets", len(unique))
# classify
mail_like = []
for name, text in sorted(unique.items()):
    low = (name + " " + text[:200]).lower()
    if any(
        x in low
        for x in (
            "mail",
            "email",
            "contract",
            "transfer",
            "sponsor",
            "negotiat",
            "accept",
            "offer",
        )
    ):
        mail_like.append(name)
print("mail-like names", len(mail_like))
for n in mail_like[:80]:
    print("-", n)

# dump one sample fully
for sample in ("contract_renewal", "sponsors_better", "social_media_promotion"):
    if sample in unique:
        print("====", sample, "len", len(unique[sample]))
        print(unique[sample][:1500])

# Also dump ALL unique names for inventory
(OUT / "_textasset_names.json").write_text(
    json.dumps(sorted(unique), ensure_ascii=False, indent=2), encoding="utf-8"
)
print("wrote names", len(unique))
