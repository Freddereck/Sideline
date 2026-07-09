# Sideline

[![BepInEx](https://img.shields.io/badge/BepInEx-IL2CPP-00A86B?style=flat-square)](https://docs.bepinex.dev/)
[![Esports Manager 2026](https://img.shields.io/badge/Esports%20Manager-2026-1b2838?style=flat-square)](https://store.steampowered.com/app/2395210/)
[![Unity IL2CPP](https://img.shields.io/badge/Unity-IL2CPP-000000?style=flat-square&logo=unity&logoColor=white)](https://unity.com/)
[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![.NET](https://img.shields.io/badge/.NET-6-512BD4?style=flat-square&logo=dotnet&logoColor=white)](https://dotnet.microsoft.com/)
[![Windows](https://img.shields.io/badge/platform-Windows-0078D6?style=flat-square&logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE)
[![mderick.dev](https://img.shields.io/badge/developed%20by-mderick.dev-46C894?style=flat-square)](https://mderick.dev)

Неофициальный советник для **Esports Manager 2026** (Windows).

Читает локальные сейвы (MessagePack), даёт рекомендации по составу, трансферам, почте, штату и турнирам. Показывает их в отдельном WinForms-оверлее (**F8** через BepInEx-плагин).

> developed by [mderick.dev](https://mderick.dev)  
> Не связан с Neurona Games. Не меняет геймплей и не кликает за вас — только чтение сейва и советы. См. [NOTICE.md](NOTICE.md).

**Topics / поиск:** `BepInEx` · `Esports Manager 2026` · `Unity IL2CPP` · `CS2` · `game mod` · `overlay` · `save analyzer` · `WinForms` · `Python`

## Что внутри

| Часть | Путь | Назначение |
|--------|------|------------|
| Python-анализатор | `em_assistant/` | Парсинг сейва → JSON / текст советов |
| Overlay | `overlay/` | WinForms UI (вкладки Обзор, Сейчас, Состав, …) |
| BepInEx-плагин | `bepinex-plugin/` | Запуск оверлея из игры, хоткей F8 |

Локальный кэш (дайджест рынка, ack чата): `%LocalAppData%\EMAssistant\`  
Сейвы игры: `%USERPROFILE%\AppData\LocalLow\NeuronaGames\EsportsManager\Save\`

## Требования

- Windows + купленная *Esports Manager 2026* (Steam)
- [Python 3.10+](https://www.python.org/downloads/)
- [.NET SDK 6+](https://dotnet.microsoft.com/download) (для сборки overlay/plugin)
- [BepInEx 6 Bleeding Edge — Unity IL2CPP win-x64](https://builds.bepinex.dev/projects/bepinex_be)

## Быстрый старт (только CLI)

Удобно положить репозиторий в корень игры как `em-assistant/` (рядом с `EsportsManager.exe`), тогда пути плагина совпадут с `..\..\BepInEx`.

```powershell
cd em-assistant
pip install -r requirements.txt

# Список слотов
python -m em_assistant.main slots

# Полный дашборд JSON (подставьте свой slot id)
python -m em_assistant.main json --slot YOUR_SLOT_ID

# Текстовый разбор (с баннером Sideline)
python -m em_assistant.main all --slot YOUR_SLOT_ID

.\run.ps1 slots
```

## Установка с оверлеем (рекомендуется)

### 1. BepInEx

1. Скачайте архив **BepInEx-Unity.IL2CPP-win-x64-*** и распакуйте **в корень игры**.
2. Запустите игру один раз и дождитесь генерации `BepInEx/interop/`.
3. При ошибке скачивания Unity base libs см. [bepinex-plugin/README.md](bepinex-plugin/README.md).

### 2. Сборка

```powershell
cd em-assistant\overlay
dotnet build -c Release

cd ..\bepinex-plugin
dotnet build -c Release
```

Плагин пишет DLL в `BepInEx/plugins/EmAssistantPlugin/` и копирует рядом собранный overlay.

### 3. В игре

1. Запустите *Esports Manager 2026*.
2. В `BepInEx/LogOutput.txt` должно быть: `Sideline … launching overlay · developed by mderick.dev`.
3. **F8** — показать / скрыть оверлей.
4. Оверлей сам выбирает актуальный слот (или укажите `--slot` при ручном запуске exe).

Ручной запуск оверлея без плагина:

```powershell
.\overlay\bin\Release\net6.0-windows\EmAssistantOverlay.exe
# или
.\overlay\bin\Release\net6.0-windows\EmAssistantOverlay.exe --slot YOUR_SLOT_ID
```

Нужен Python в `PATH`: оверлей вызывает `python -m em_assistant.main json …`.

## Вкладки оверлея

Обзор · **Сейчас** (что сделать / можно ли скипнуть день) · Состав · Почта · Чат · Скаутинг · Трансферы · Штат · Спонсоры · Бюджет · Карты · Матч

## Структура репозитория

```
em-assistant/
├── em_assistant/          # Python package (Sideline)
│   ├── analyzers/
│   ├── branding.py
│   ├── save_loader.py
│   ├── dashboard.py
│   └── main.py
├── overlay/               # WinForms (.NET 6)
├── bepinex-plugin/        # BepInEx IL2CPP launcher
├── docs/
├── requirements.txt
├── run.ps1 / run.bat
├── LICENSE                # MIT
├── NOTICE.md
└── CONTRIBUTING.md
```

## Чего нет в репозитории (намеренно)

- Бинарники игры, `GameAssembly.dll`, BepInEx `interop/`
- Собранные `.dll` / `.exe` (собирайте сами)
- Дампы почты / сейвов / личные слоты

## Лицензия

Код — [MIT](LICENSE). Игра и её ассеты принадлежат правообладателям. См. [NOTICE.md](NOTICE.md).

## Contributing

См. [CONTRIBUTING.md](CONTRIBUTING.md). Issues/PR по парсингу сейва и качеству советов приветствуются; автопилот и читы — нет.

---

**Sideline** · developed by [mderick.dev](https://mderick.dev)
