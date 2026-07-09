from __future__ import annotations

import json
import re
from pathlib import Path

import UnityPy

ROOT = Path(r"c:\Program Files (x86)\Steam\steamapps\common\Esports Manager 2026")
AA = ROOT / "EsportsManager_Data" / "StreamingAssets" / "aa" / "StandaloneWindows64"
OUT = Path(__file__).resolve().parents[1] / "em_assistant" / "data"
OUT.mkdir(parents=True, exist_ok=True)

# Also shared keys bundle from earlier conversation
SHARED = AA / "2399291c290e6afd7cd60dac439d0ce5.bundle"

MAIL_KEY_RE = re.compile(
    r"(?i)(email|mail|contract|transfer|sponsor|scout|renewal|negotiat|accept|decline|"
    r"hiring|lawsuit|offer|agreed|collapsed|bench|firesale|arrival|signing|counter|"
    r"demand|loan|media|presence|invite|tournament)"
)


def extract_string_table(path: Path) -> dict[str, str]:
    """Return key -> value from Unity Localization StringTable assets."""
    env = UnityPy.load(str(path))
    entries: dict[str, str] = {}
    for obj in env.objects:
        if obj.type.name not in ("MonoBehaviour", "TextAsset"):
            continue
        tree = None
        try:
            tree = obj.read_typetree()
        except Exception:
            pass
        if isinstance(tree, dict):
            # Unity Localization StringTable: m_TableData list of {m_Key, m_Id, m_Localized}
            name = tree.get("m_Name") or tree.get("TableCollectionName") or ""
            data = tree.get("m_TableData") or tree.get("m_Entries") or tree.get("entries")
            if isinstance(data, list):
                for e in data:
                    if not isinstance(e, dict):
                        continue
                    key = e.get("m_Key") or e.get("Key") or e.get("key")
                    val = e.get("m_Localized") or e.get("Value") or e.get("value") or e.get("m_Value")
                    if key is None and "m_Id" in e:
                        key = str(e.get("m_Id"))
                    if key is not None and val is not None:
                        entries[str(key)] = str(val)
                if data:
                    print(path.name, "table", name, "entries", len(data), "got", len(entries))
            # SharedTableData: m_Entries with m_Key / m_Id
            shared = tree.get("m_Entries")
            if isinstance(shared, list) and "Shared" in str(name):
                for e in shared:
                    if isinstance(e, dict) and e.get("m_Key"):
                        entries[str(e["m_Key"])] = str(e.get("m_Id", ""))
            # dump structure sample once
            if not hasattr(extract_string_table, "_dumped") and tree.get("m_TableData"):
                sample = {k: (type(v).__name__ if not isinstance(v, (str, int, float, bool, type(None))) else v) for k, v in tree.items()}
                (OUT / "_stringtable_shape.json").write_text(
                    json.dumps({"name": name, "keys": sample, "first": tree.get("m_TableData", [None])[0]}, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8",
                )
                extract_string_table._dumped = True
        # TextAsset fallback
        try:
            d = obj.read()
            script = getattr(d, "m_Script", None)
            if script is not None:
                text = script.decode("utf-8", "replace") if isinstance(script, bytes) else str(script)
                if "m_Localized" in text or "TransferAgreed" in text:
                    print("TextAsset hit", getattr(d, "m_Name", ""), len(text))
        except Exception:
            pass
    return entries


def main() -> None:
    en_path = AA / "localization-string-tables-en_assets_all.bundle"
    ru_path = AA / "localization-string-tables-ru-ru_assets_all.bundle"
    # find shared keys
    shared_paths = list(AA.glob("*.bundle"))
    print("bundles", [p.name for p in shared_paths])

    en = extract_string_table(en_path)
    ru = extract_string_table(ru_path)

    # Also try every bundle for SharedTableData / more entries
    all_en_like: dict[str, str] = dict(en)
    for p in shared_paths:
        if "localization" not in p.name and "2399291c" not in p.name:
            # still try shared key table
            if p.stat().st_size > 5_000_000:
                continue
        try:
            extra = extract_string_table(p)
        except Exception as e:
            print("fail", p.name, e)
            continue
        for k, v in extra.items():
            if k not in all_en_like or (isinstance(v, str) and len(v) > len(str(all_en_like.get(k, "")))):
                all_en_like[k] = v

    print("en entries", len(en), "ru", len(ru), "merged", len(all_en_like))

    # Filter mail-related
    mail_en = {k: v for k, v in en.items() if MAIL_KEY_RE.search(k) or MAIL_KEY_RE.search(v)}
    mail_ru = {k: v for k, v in ru.items() if MAIL_KEY_RE.search(k) or (k in mail_en)}

    # If keys are numeric IDs, match by shared table
    (OUT / "_loc_en_sample.json").write_text(
        json.dumps({k: en[k] for k in list(en)[:50]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (OUT / "_loc_mail_en.json").write_text(json.dumps(mail_en, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "_loc_mail_ru.json").write_text(json.dumps(mail_ru, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "_loc_en_all.json").write_text(json.dumps(en, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "_loc_ru_all.json").write_text(json.dumps(ru, ensure_ascii=False, indent=2), encoding="utf-8")
    print("mail_en", len(mail_en), "mail_ru", len(mail_ru))
    for k, v in list(mail_en.items())[:30]:
        print(k, "=>", v[:80].replace("\n", " "))


if __name__ == "__main__":
    main()
