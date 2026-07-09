# BepInEx plugin for Sideline

Полная установка — в [корневом README](../README.md).

developed by [mderick.dev](https://mderick.dev)

## Сборка

Нужны: BepInEx IL2CPP в корне игры, хотя бы один запуск игры (`BepInEx/interop/`), .NET SDK 6+.

```powershell
cd overlay
dotnet build -c Release
cd ..\bepinex-plugin
dotnet build -c Release
```

`EmAssistantPlugin.csproj` ожидает игру на два уровня выше (`GameDir=..\..\`), т.е. репозиторий лежит как:

```
Esports Manager 2026/
├── EsportsManager.exe
├── BepInEx/
└── em-assistant/          ← этот репозиторий
    ├── bepinex-plugin/
    └── overlay/
```

Если клонируете отдельно — поправьте `<GameDir>` в `.csproj` или скопируйте собранные файлы вручную в `BepInEx/plugins/EmAssistantPlugin/`.

## Unity base libraries

Если BepInEx не может скачать libs для Unity 6000.x:

1. Положите zip в `BepInEx/unity-libs/` (не распаковывать).
2. В `BepInEx/config/BepInEx.cfg` укажите локальный источник, например:
   `UnityBaseLibrariesSource = 6000.3.12.zip`
3. Перезапустите игру.

Версию Unity смотрите в логе / папке игры — она может меняться с патчами.

## Поведение

Плагин только запускает `EmAssistantOverlay.exe` и обрабатывает **F8**. Анализ делает Python по сейвам; инжекта действий в игру нет.
