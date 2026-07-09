# Dev notes: critical gaps (historical)

Внутренний чеклист пробелов советника. Актуальность отдельных пунктов может устареть — сверяйтесь с кодом.

## Правила

1. Язык советов — русский, коротко и по делу.
2. Не ломать анализаторы; расширять `SaveGame` / `models` аккуратно.
3. `PlayerProfile.map_skills` — атрибуты 0–19, **не** рейтинги карт.
4. Smoke: `python -m em_assistant.main json --slot <id>` не должен падать.
5. Overlay: остановить `EmAssistantOverlay` → `dotnet build -c Release` → деплой в `BepInEx/plugins/EmAssistantPlugin/`.

## Закрытые / целевые треки (кратко)

| Track | Тема |
|-------|------|
| A | `contract_end` из `record[11][2]`, форма/тренды по MapStats |
| B | Турнирная подготовка, map pool / tactics |
| C | Контры в переговорах, лейблы спонсорских req |
| D | Вкладки overlay: трансферы, карты, «Сейчас» |
| E | Скаут: FA-рынок, локи SlotData[32], роли AWPer/Rifler + secondary + IGL |
| F | CEO = игрок (не заменять); CFO отдельно; дайджесты → `market_intel.json` |

## Роли (CS2 save model)

| Поле | Смысл |
|------|--------|
| `record[18]` | primary: `1` AWPer, `2` Rifler |
| `record[19]` | secondary: Entry / Support / Lurker / 2nd Sniper |
| `record[23]` | IGL flag |

Живой рынок ≈ free agents (`team` пустой). Завершённые сделки — SlotData[5], не листинги.

## Не делать в публичном репо

Дампы сейвов, почты, hardcoded slot id чужих карьер, бинарники игры.
