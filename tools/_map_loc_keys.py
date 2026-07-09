"""Extract EmailsDataBase* localization keys properly:
shared key name (id) -> en/ru localized value.
Also dump mail-related SimUi entries by key name.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import UnityPy

ROOT = Path(r"c:\Program Files (x86)\Steam\steamapps\common\Esports Manager 2026")
AA = ROOT / "EsportsManager_Data" / "StreamingAssets" / "aa" / "StandaloneWindows64"
OUT = Path(__file__).resolve().parents[1] / "em_assistant" / "data"
OUT.mkdir(parents=True, exist_ok=True)

SHARED = AA / "2399291c290e6afd7cd60dac439d0ce5.bundle"


def load_shared_keys(path: Path) -> dict[int, str]:
    """m_Id -> m_Key from SharedTableData."""
    env = UnityPy.load(str(path))
    id_to_key: dict[int, str] = {}
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        try:
            tree = obj.read_typetree()
        except Exception:
            continue
        if not isinstance(tree, dict):
            continue
        entries = tree.get("m_Entries")
        if not isinstance(entries, list):
            continue
        name = tree.get("m_Name") or ""
        if "Shared" not in name and "Shared" not in str(tree.get("m_TableCollectionName", "")):
            # SharedTableData usually has m_Entries with m_Key + m_Id
            if not entries or not isinstance(entries[0], dict) or "m_Key" not in entries[0]:
                continue
        for e in entries:
            if not isinstance(e, dict):
                continue
            key = e.get("m_Key")
            eid = e.get("m_Id")
            if key is not None and eid is not None:
                id_to_key[int(eid)] = str(key)
        print("shared", name, "keys", len(entries), "total", len(id_to_key))
    return id_to_key


def load_locale_by_id(path: Path) -> dict[int, str]:
    """m_Id -> m_Localized from StringTable."""
    env = UnityPy.load(str(path))
    out: dict[int, str] = {}
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        try:
            tree = obj.read_typetree()
        except Exception:
            continue
        if not isinstance(tree, dict):
            continue
        data = tree.get("m_TableData")
        if not isinstance(data, list):
            continue
        name = tree.get("m_Name") or ""
        for e in data:
            if not isinstance(e, dict):
                continue
            eid = e.get("m_Id")
            val = e.get("m_Localized")
            if eid is not None and val is not None:
                out[int(eid)] = str(val)
        print("locale", path.name, name, "rows", len(data))
    return out


def main() -> None:
    id_to_key = load_shared_keys(SHARED)
    en_ids = load_locale_by_id(AA / "localization-string-tables-en_assets_all.bundle")
    ru_ids = load_locale_by_id(AA / "localization-string-tables-ru-ru_assets_all.bundle")

    en_by_key: dict[str, str] = {}
    ru_by_key: dict[str, str] = {}
    for eid, key in id_to_key.items():
        if eid in en_ids:
            en_by_key[key] = en_ids[eid]
        if eid in ru_ids:
            ru_by_key[key] = ru_ids[eid]

    print("mapped en", len(en_by_key), "ru", len(ru_by_key), "shared", len(id_to_key))

    # Mail-related keys
    pat = re.compile(
        r"(?i)(email|mail|contract|transfer|sponsor|scout|renewal|negotiat|accept|decline|"
        r"hiring|lawsuit|offer|agreed|collapsed|bench|firesale|arrival|signing|counter|"
        r"demand|loan|media|invite|tournament|soft.?reject|confirm.?offer)"
    )
    mail_keys = sorted({k for k in set(en_by_key) | set(ru_by_key) if pat.search(k)})
    mail_map = {
        k: {"en": en_by_key.get(k), "ru": ru_by_key.get(k)}
        for k in mail_keys
    }
    (OUT / "loc_mail_keys.json").write_text(
        json.dumps(mail_map, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT / "loc_en_by_key.json").write_text(
        json.dumps(en_by_key, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT / "loc_ru_by_key.json").write_text(
        json.dumps(ru_by_key, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("mail keys", len(mail_keys))
    for k in mail_keys[:40]:
        print(k, "|", (en_by_key.get(k) or "")[:60], "|", (ru_by_key.get(k) or "")[:60])

    # Check specific known keys from DLL
    for k in [
        "TransferAgreedBody_v1",
        "TransferAgreedSubject",
        "ScoutReportSubject",
        "RenewalDeclineSubject",
        "SponsorSoftRejectText",
        "ContractExpiryInterestBody",
        "FirstEmail",
        "StatusContractSigned",
    ]:
        print("LOOKUP", k, "en=", en_by_key.get(k), "ru=", ru_by_key.get(k))


if __name__ == "__main__":
    main()
