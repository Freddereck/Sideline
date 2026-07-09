from __future__ import annotations

import json
import re
from pathlib import Path

import UnityPy

ROOT = Path(r"c:\Program Files (x86)\Steam\steamapps\common\Esports Manager 2026")
OUT = Path(__file__).resolve().parents[1] / "em_assistant" / "data"
OUT.mkdir(parents=True, exist_ok=True)

# Search likely containers for EmailsDataBase*
candidates = [
    ROOT / "EsportsManager_Data" / "resources.assets",
    ROOT / "EsportsManager_Data" / "sharedassets0.assets",
    ROOT / "EsportsManager_Data" / "sharedassets1.assets",
    ROOT / "EsportsManager_Data" / "sharedassets2.assets",
    ROOT / "EsportsManager_Data" / "sharedassets3.assets",
    ROOT / "EsportsManager_Data" / "globalgamemanagers.assets",
]
# plus addressable bundles
aa = ROOT / "EsportsManager_Data" / "StreamingAssets" / "aa" / "StandaloneWindows64"
if aa.exists():
    candidates.extend(sorted(aa.glob("*.bundle")))

found = []
for path in candidates:
    if not path.exists():
        continue
    try:
        env = UnityPy.load(str(path))
    except Exception as e:
        print("fail", path.name, e)
        continue
    for obj in env.objects:
        if obj.type.name not in ("MonoBehaviour", "TextAsset", "ScriptableObject"):
            continue
        try:
            d = obj.read()
        except Exception:
            continue
        name = getattr(d, "m_Name", "") or ""
        if "Email" not in name and "email" not in name and "Mail" not in name:
            continue
        found.append((path.name, obj.type.name, name, obj.path_id))
        print("FOUND", path.name, obj.type.name, name, "path_id", obj.path_id)

print("total found", len(found))

# If we found EmailsDataBase*, dump fields
for path_name, typ, name, path_id in found:
    if not name.startswith("EmailsDataBase"):
        continue
    path = next(p for p in candidates if p.name == path_name)
    env = UnityPy.load(str(path))
    for obj in env.objects:
        if obj.path_id != path_id:
            continue
        d = obj.read()
        print("====", name, "====")
        attrs = [a for a in dir(d) if not a.startswith("_")]
        print("attrs", attrs)
        # dump tree via object_reader type tree if possible
        raw = {}
        for a in attrs:
            if a in ("save", "set_object_reader", "object_reader", "assets_file", "references"):
                continue
            try:
                v = getattr(d, a)
            except Exception:
                continue
            if isinstance(v, (str, int, float, bool)) or v is None:
                raw[a] = v
            elif isinstance(v, list):
                raw[a] = f"list[{len(v)}]"
                if v:
                    print(" sample list", a, type(v[0]), v[0])
            else:
                raw[a] = str(type(v))
        print(raw)
        # If list of emails
        for field in ("Emails", "emails", "m_Emails", "Items", "items", "Entries", "entries", "Data", "data", "Contents", "contents"):
            if hasattr(d, field):
                items = getattr(d, field)
                print("field", field, type(items), len(items) if hasattr(items, "__len__") else "")
                if isinstance(items, list) and items:
                    e0 = items[0]
                    print("e0", e0)
                    if hasattr(e0, "__dict__"):
                        print(e0.__dict__)
                    else:
                        for aa in dir(e0):
                            if aa.startswith("m_") or aa[0].isupper():
                                try:
                                    print(" ", aa, getattr(e0, aa))
                                except Exception:
                                    pass
