from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(r"c:\Program Files (x86)\Steam\steamapps\common\Esports Manager 2026")
needles = [
    b"happy to accept",
    b"satisfied with the contract",
    b"media presence and reach",
    b"stronger media",
    b"ending negotiations after",
    b"positions on the contract are too far",
    b"Transfer negotiations",
    b"Contract negotiations",
    b"Sponsorship cooperation",
    b"officially present our proposal",
    b"potential transfer",
    b"I accept the offer",
    b"without any reservations",
    b"looks in order",
    b"MailSubject",
    b"EmailSubject",
    b"mail_subject",
    b"contract_accept",
    b"sponsor_reject",
]

search_roots = [
    ROOT / "EsportsManager_Data",
    ROOT / "BepInEx" / "interop",
    ROOT / "GameAssembly.dll",
]

files: list[Path] = []
for root in search_roots:
    if root.is_file():
        files.append(root)
        continue
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() in {".dll", ".assets", ".bundle", ".resource", ".ress", ".emdb", ".bin", ".json", ".txt"}:
            files.append(p)
        elif p.name.startswith("sharedassets") or p.name.startswith("level") or p.name == "resources.assets":
            files.append(p)

print("files", len(files))
hits = 0
for p in files:
    try:
        data = p.read_bytes()
    except OSError:
        continue
    for n in needles:
        idx = data.find(n)
        if idx < 0:
            # try utf-16le
            n16 = n.decode("ascii", "ignore").encode("utf-16le")
            idx = data.find(n16)
            enc = "u16" if idx >= 0 else ""
        else:
            enc = "u8"
        if idx >= 0:
            hits += 1
            ctx = data[max(0, idx - 40) : idx + len(n) + 80]
            print("HIT", p.relative_to(ROOT) if str(p).startswith(str(ROOT)) else p.name, enc, n[:40], "at", idx)
            print(" ", ctx[:120])
print("total hits", hits)
