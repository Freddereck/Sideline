# Contributing

## Scope

PRs that improve save parsing, advice quality, overlay UX, or docs are welcome.

Out of scope for this repo:

- Exploits, save editors that write cheats, or auto-play / input injection
- Shipping game DLLs, BepInEx interop, or Unity libraries
- Personal save dumps, mail dumps, or slot IDs from private careers

## Dev setup

1. Clone into (or next to) the game folder so `bepinex-plugin` can resolve `..\..\BepInEx`.
2. Python 3.10+: `pip install -r requirements.txt`
3. .NET SDK 6+ for overlay + plugin
4. BepInEx IL2CPP installed and game launched once (generates `BepInEx/interop/`)

```powershell
# Python smoke
python -m em_assistant.main slots
python -m em_assistant.main json --slot <your_slot_id>

# Overlay
cd overlay
dotnet build -c Release

# Plugin (copies overlay next to itself when built)
cd ..\bepinex-plugin
dotnet build -c Release
```

## Style

- Advice text: Russian, short, actionable
- Prefer extending `SaveGame` / analyzers over one-off hacks
- Do not invent map ratings from `PlayerProfile.map_skills` (those are attribute slots 0–19)

## Pull requests

- One focused change per PR
- No secrets, no personal AppData paths, no binary dumps
- Describe how you tested (CLI command + slot optional)
