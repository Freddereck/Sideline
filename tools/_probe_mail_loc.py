from __future__ import annotations

from pathlib import Path

ROOT = Path(r"c:\Program Files (x86)\Steam\steamapps\common\Esports Manager 2026")
paths = [
    ROOT / "BepInEx" / "interop" / "EsportsManager.dll",
    ROOT / "GameAssembly.dll",
    ROOT / "EsportsManager_Data" / "resources.assets",
    ROOT / "EsportsManager_Data" / "StreamingAssets" / "default.emdb",
]
needles = [
    b"EMDB",
    b"EmailTemplate",
    b"MailTemplate",
    b"ContractNegot",
    b"media presence",
    b"TransferNegot",
    b"SponsorshipProposal",
    b"MailBody",
    b"EmailBody",
    b"StringTable",
    b"default.emdb",
    b".emdb",
    b"happy to accept",
    b"satisfied with the contract",
    b"Sponsorship cooperation",
    b"Transfer negotiations",
    b"Contract negotiations",
    "полностью удовлетвор".encode("utf-8"),
    "рад принять".encode("utf-8"),
    "медийным присутствием".encode("utf-8"),
    "переговоры по контракту".encode("utf-8"),
    "переговоры по трансферу".encode("utf-8"),
    "Предложение спонсорского".encode("utf-8"),
]

for p in paths:
    data = p.read_bytes()
    print("===", p.name, len(data))
    for n in needles:
        idx = data.find(n)
        if idx >= 0:
            print(" HIT", n[:50], "at", idx)
            print("  ctx", data[max(0, idx - 30) : idx + 80])
