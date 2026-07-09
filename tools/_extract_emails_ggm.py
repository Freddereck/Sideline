from __future__ import annotations

import json
from pathlib import Path

import UnityPy
from UnityPy.enums import ClassIDType

ROOT = Path(r"c:\Program Files (x86)\Steam\steamapps\common\Esports Manager 2026")
ASSETS = ROOT / "EsportsManager_Data" / "globalgamemanagers.assets"
OUT = Path(__file__).resolve().parents[1] / "em_assistant" / "data"
OUT.mkdir(parents=True, exist_ok=True)

env = UnityPy.load(str(ASSETS))
print("objects", len(env.objects))
type_counts = {}
for obj in env.objects:
    type_counts[obj.type.name] = type_counts.get(obj.type.name, 0) + 1
print("types", sorted(type_counts.items(), key=lambda x: -x[1])[:30])

# Find anything with Email in name via type tree / raw
email_objs = []
for obj in env.objects:
    try:
        d = obj.read()
    except Exception as e:
        continue
    name = getattr(d, "m_Name", None) or getattr(d, "name", None) or ""
    if name and ("Email" in str(name) or "email" in str(name)):
        email_objs.append((obj.type.name, name, obj.path_id))
        print("named", obj.type.name, name, obj.path_id)

print("named email objs", len(email_objs))

# Try reading MonoBehaviours with typetree
for obj in env.objects:
    if obj.type.name != "MonoBehaviour":
        continue
    try:
        tree = obj.read_typetree()
    except Exception:
        continue
    if not isinstance(tree, dict):
        continue
    name = tree.get("m_Name") or ""
    blob = json.dumps(tree, ensure_ascii=False, default=str)
    if "Email" in name or "EmailsDataBase" in blob[:500] or ("EmailsDataBase" in blob and name):
        print("MB", name, "keys", list(tree.keys())[:20], "size", len(blob))
        if "EmailsDataBase" in name or name.startswith("Emails"):
            outp = OUT / f"_emails_{name}.json"
            # truncate huge
            if len(blob) > 5_000_000:
                print("too big, writing truncated keys only")
                outp.write_text(json.dumps({k: type(v).__name__ for k, v in tree.items()}, indent=2), encoding="utf-8")
            else:
                outp.write_text(json.dumps(tree, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print("wrote", outp, "bytes", outp.stat().st_size)
