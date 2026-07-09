from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from em_assistant.analyzers.budget import analyze_budget
from em_assistant.analyzers.chat import analyze_dialogues
from em_assistant.analyzers.mail import analyze_mail
from em_assistant.analyzers.match import analyze_last_loss, analyze_last_map
from em_assistant.analyzers.roster import analyze_roster
from em_assistant.analyzers.scout import analyze_scouting
from em_assistant.analyzers.sponsors import analyze_sponsors
from em_assistant.analyzers.staff import analyze_staff
from em_assistant.analyzers.transfer import analyze_transfers
from em_assistant.branding import (
    APP_NAME,
    APP_TAGLINE,
    APP_VERSION,
    CREDIT,
    print_banner,
    should_show_banner,
)
from em_assistant.dashboard import build_dashboard
from em_assistant.memory import (
    ack_all_pending,
    ack_chat,
    ingest_market_from_save,
    player_history,
    recent_moves,
)
from em_assistant.models import Recommendation
from em_assistant.save_loader import DEFAULT_SAVE_ROOT, SaveGame, describe_slots

PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}
PRIORITY_LABEL = {
    "high": "[!] ВАЖНО",
    "medium": "[~] Средне",
    "low": "[.] Инфо",
}
CATEGORY_LABEL = {
    "match": "Матч",
    "transfer": "Трансфер",
    "scout": "Скаутинг",
    "tactics": "Тактика",
    "tournament": "Турнир",
    "form": "Форма",
    "now": "Сейчас",
    "mail": "Почта",
    "chat": "Чат",
    "roster": "Состав",
    "staff": "Штат",
    "overview": "Обзор",
    "budget": "Бюджет",
    "sponsor": "Спонсоры",
}


def print_header(save: SaveGame) -> None:
    print(f"  Менеджер:  {save.manager_name}")
    print(f"  Команда:   {save.display_team} ({save.team_tag})")
    print(f"  Слот:      {save.slot_id}")
    if save.current_date:
        print(f"  Дата:      {save.current_date.strftime('%d.%m.%Y')}")
    print(f"  Состав:    {len(save.get_roster())} игроков")
    print(f"  Бюджет:    {save.budget:,}")
    print("  " + "─" * 52)
    print()


def print_footer() -> None:
    print("  " + "─" * 52)
    print(f"  {CREDIT}")
    print()


def print_recommendations(recs: list[Recommendation], section: str) -> None:
    if not recs:
        return
    print(f"--- {section} ---")
    print()
    recs = sorted(recs, key=lambda r: PRIORITY_ORDER.get(r.priority, 9))
    for rec in recs:
        label = PRIORITY_LABEL.get(rec.priority, rec.priority)
        cat = CATEGORY_LABEL.get(rec.category, rec.category)
        print(f"{label} | {cat}")
        print(f"  {rec.title}")
        if rec.detail:
            print(f"  {rec.detail}")
        print()


def _map_stats_mtime(slot_dir: Path) -> float:
    files = list(slot_dir.glob("MapOverallRecord/MapStats_*.mpack"))
    if not files:
        return 0.0
    return max(f.stat().st_mtime for f in files)


def _slot_mtime(slot_dir: Path) -> float:
    path = slot_dir / "SlotData.mpack"
    return path.stat().st_mtime if path.exists() else 0.0


def _map_count(save: SaveGame) -> int:
    return len(save.iter_map_results())


def _actionable_mail_fingerprint(save: SaveGame) -> tuple[int, str]:
    fp = save.mail_fingerprint()
    count = int(fp.split("#", 1)[0]) if "#" in fp else 0
    return count, fp


def cmd_watch(save: SaveGame, interval: int, last_any: bool) -> int:
    print("Режим наблюдения запущен.")
    print("- Матч: только если вырос счётчик MapStats (не при skip day).")
    print("- Почта: скаут / трансфер / контракт / новости рынка.")
    print("- Чат: новые «Разговор» в социальном чате.")
    print("Ctrl+C для выхода.")
    print()

    slot_dir = save.slot_dir
    last_map_mtime = _map_stats_mtime(slot_dir)
    last_slot_mtime = _slot_mtime(slot_dir)
    last_map_count = _map_count(save)
    last_mail_count, last_mail_fp = _actionable_mail_fingerprint(save)

    while True:
        time.sleep(interval)
        current_map_mtime = _map_stats_mtime(slot_dir)
        current_slot_mtime = _slot_mtime(slot_dir)

        map_changed = current_map_mtime > last_map_mtime
        slot_changed = current_slot_mtime > last_slot_mtime
        if not map_changed and not slot_changed:
            continue

        save = SaveGame.load(save.slot_dir.parent, save.slot_id)
        new_map_count = _map_count(save)
        new_mail_count, new_mail_fp = _actionable_mail_fingerprint(save)

        if map_changed:
            last_map_mtime = current_map_mtime
        if slot_changed:
            last_slot_mtime = current_slot_mtime

        really_new_map = map_changed and new_map_count > last_map_count
        really_new_mail = new_mail_count > last_mail_count or (
            new_mail_count == last_mail_count and new_mail_fp != last_mail_fp and new_mail_count > 0
        )

        if not really_new_map and not really_new_mail:
            # Skip day / autosave without match or actionable mail
            continue

        print()
        print_header(save)

        if really_new_map:
            last_map = save.iter_map_results()[-1]
            if last_map.won:
                print(">>> Новая карта сыграна — ПОБЕДА")
                print_recommendations(analyze_last_map(save), "Анализ матча")
            else:
                print(">>> Новая карта сыграна — ПОРАЖЕНИЕ")
                print_recommendations(
                    analyze_last_map(save) if last_any else analyze_last_loss(save),
                    "Анализ матча",
                )
            last_map_count = new_map_count

        if really_new_mail:
            print(">>> Новые письма / разговоры")
            print_recommendations(analyze_dialogues(save), "Чат / Разговоры")
            print_recommendations(analyze_mail(save), "Почта")
            last_mail_count, last_mail_fp = new_mail_count, new_mail_fp


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sideline",
        description=f"{APP_NAME} v{APP_VERSION} — {APP_TAGLINE}",
        epilog=CREDIT,
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="all",
        choices=[
            "all",
            "match",
            "transfer",
            "scout",
            "mail",
            "chat",
            "roster",
            "staff",
            "budget",
            "sponsors",
            "slots",
            "watch",
            "json",
            "state",
            "ack-chat",
            "market",
        ],
    )
    parser.add_argument("--slot", help="ID слота сохранения")
    parser.add_argument("--save-root", type=Path, default=DEFAULT_SAVE_ROOT)
    parser.add_argument(
        "--last-map",
        action="store_true",
        help="Анализировать последнюю карту, не только поражение",
    )
    parser.add_argument(
        "--include-match",
        action="store_true",
        help="Для json: включить секцию match",
    )
    parser.add_argument("--interval", type=int, default=5)
    parser.add_argument("--person-key", help="Для ack-chat: UUID человека")
    parser.add_argument("--scenario-id", type=int, help="Для ack-chat: id сценария")
    parser.add_argument("--person-name", default="", help="Для ack-chat: имя")
    parser.add_argument("--choice", default="", help="Для ack-chat: выбранный ответ")
    parser.add_argument("--all", action="store_true", help="ack-chat: все pending")
    parser.add_argument("--nick", help="market: история ника")
    parser.add_argument("--limit", type=int, default=20, help="market: лимит строк")
    return parser


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

    args = build_parser().parse_args(argv)
    human = should_show_banner(args.command)
    if human:
        print_banner()

    if args.command == "slots":
        rows = describe_slots(args.save_root)
        print(json.dumps({"ok": True, "slots": rows, "save_root": str(args.save_root)}, ensure_ascii=False))
        return 0

    try:
        save = SaveGame.load(args.save_root, args.slot)
    except FileNotFoundError as exc:
        if args.command in ("json", "state"):
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 1
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1

    if args.command == "watch":
        try:
            print_header(save)
            return cmd_watch(save, args.interval, args.last_map) or 0
        except KeyboardInterrupt:
            print("\nВыход.")
            print_footer()
            return 0

    if args.command == "json":
        payload = build_dashboard(save, include_match=args.include_match or args.last_map)
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    if args.command == "state":
        maps = save.iter_map_results()
        print(
            json.dumps(
                {
                    "ok": True,
                    "slot": save.slot_id,
                    "date": save.current_date.isoformat() if save.current_date else None,
                    "mail_fp": save.mail_fingerprint(),
                    "map_count": len(maps),
                    "unread_mail": sum(1 for e in save.get_emails() if not e.is_read),
                    "pending_chats": len(save.get_pending_dialogues()),
                    "days_since_match": save.days_since_last_map(),
                },
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "ack-chat":
        if args.all:
            n = ack_all_pending(save)
            print(json.dumps({"ok": True, "acked": n, "slot": save.slot_id}, ensure_ascii=False))
            return 0
        if not args.person_key or args.scenario_id is None:
            # Default: ack first pending (overlay one-click)
            pending = save.get_pending_dialogues(include_acked=True)
            if not pending:
                print(json.dumps({"ok": True, "acked": 0, "detail": "nothing pending"}, ensure_ascii=False))
                return 0
            msg = pending[0]
            ack_chat(
                save.slot_id,
                msg.person_key,
                msg.scenario_id,
                person_name=msg.person_name,
                choice=args.choice or "",
            )
            print(
                json.dumps(
                    {
                        "ok": True,
                        "acked": 1,
                        "person": msg.person_name,
                        "person_key": msg.person_key,
                        "scenario_id": msg.scenario_id,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        ack_chat(
            save.slot_id,
            args.person_key,
            args.scenario_id,
            person_name=args.person_name,
            choice=args.choice,
        )
        print(
            json.dumps(
                {
                    "ok": True,
                    "acked": 1,
                    "person_key": args.person_key,
                    "scenario_id": args.scenario_id,
                },
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "market":
        stats = ingest_market_from_save(save)
        if args.nick:
            hist = player_history(args.nick)
            print(
                json.dumps(
                    {"ok": True, "nick": args.nick, "moves": hist, "stats": stats},
                    ensure_ascii=False,
                )
            )
            return 0
        print(
            json.dumps(
                {
                    "ok": True,
                    "stats": stats,
                    "recent": recent_moves(args.limit),
                },
                ensure_ascii=False,
            )
        )
        return 0

    print_header(save)

    if args.command == "match":
        print_recommendations(
            analyze_last_map(save) if args.last_map else analyze_last_loss(save),
            "Анализ матча",
        )
    elif args.command == "transfer":
        print_recommendations(analyze_transfers(save), "Трансферы")
    elif args.command == "scout":
        print_recommendations(analyze_scouting(save), "Скаутинг")
    elif args.command == "mail":
        print_recommendations(analyze_mail(save), "Почта")
    elif args.command == "chat":
        print_recommendations(analyze_dialogues(save), "Чат / Разговоры")
    elif args.command == "roster":
        print_recommendations(analyze_roster(save), "Состав")
    elif args.command == "staff":
        print_recommendations(analyze_staff(save), "Штат")
    elif args.command == "budget":
        print_recommendations(analyze_budget(save), "Бюджет")
    elif args.command == "sponsors":
        print_recommendations(analyze_sponsors(save), "Спонсоры")
    else:
        for hint in save.upcoming_hints():
            print(f"[.] {hint}")
        print()
        print_recommendations(analyze_roster(save), "Состав")
        print_recommendations(analyze_dialogues(save), "Чат / Разговоры")
        print_recommendations(analyze_mail(save), "Почта")
        print_recommendations(analyze_transfers(save), "Трансферы")
        print_recommendations(analyze_scouting(save), "Скаутинг")
        print_recommendations(analyze_staff(save), "Штат")
        print_recommendations(analyze_budget(save), "Бюджет")
        print_recommendations(analyze_sponsors(save), "Спонсоры")

    print_footer()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
