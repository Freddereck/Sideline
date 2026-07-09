from __future__ import annotations

import re
from datetime import timedelta

from ..memory import recent_moves
from ..models import Recommendation
from ..save_loader import SaveGame
from .person_eval import evaluate_player, evaluate_staff_member
from .player_eval import pick_weakest_roster_player, score_player
from .scout import _missing_tech_roles


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "")


def analyze_now(save: SaveGame) -> list[Recommendation]:
    """What to do right now vs skip days until next event."""
    recs: list[Recommendation] = []
    roster = save.get_roster()
    starters = [p for p in roster if p.is_starter] or roster
    snap = save.get_budget_snapshot()
    spend = save.transfer_spend_budget()
    pending = save.get_pending_dialogues()
    offers = [o for o in save.get_transfer_offers() if o.is_active]
    unread = [e for e in save.get_emails() if not e.is_read]

    # --- Horizon / next event ---
    events = _upcoming_events(save)
    next_event = events[0] if events else None
    if next_event:
        days = next_event["days"]
        recs.append(
            Recommendation(
                priority="high" if days <= 7 else "medium",
                category="now",
                title=f"Горизонт: {next_event['title']} · через {days} дн.",
                detail=(
                    f"{next_event['detail']} "
                    + (
                        "До события есть время на 1–2 точечных действия (продажа/скаут/почта), "
                        "потом лучше не ломать основу."
                        if days <= 10
                        else "Дальнее событие — можно спокойно закрывать штат/рынок."
                    )
                ),
                meta={"kind": "horizon", **next_event},
            )
        )
    else:
        recs.append(
            Recommendation(
                priority="low",
                category="now",
                title="Горизонт: явного дедлайна в почте нет",
                detail=(
                    "Можно закрывать текущие задачи или скипнуть день, "
                    "если нет чата/офферов/непрочитанного."
                ),
                meta={"kind": "horizon", "days": None},
            )
        )

    do_now: list[str] = []
    wait: list[str] = []
    skip_ok = True

    # Chat
    if pending:
        skip_ok = False
        names = ", ".join(m.person_name for m in pending[:3])
        do_now.append(f"Ответить в чате: {names}")
        recs.append(
            Recommendation(
                priority="high",
                category="now",
                title=f"Сейчас: чат ({len(pending)})",
                detail=f"Ждут ответа: {names}. Открой вкладку «Чат».",
                meta={"kind": "action", "area": "chat"},
            )
        )

    # Unread actionable mail (not digests)
    actionable_unread = [
        e
        for e in unread
        if e.attach_type in (0, 4, 9)
        or "переговор" in _strip_tags(e.subject).lower()
        or "контракт" in _strip_tags(e.subject).lower()
        or "турнир" in _strip_tags(e.subject).lower()
        or "квалификац" in _strip_tags(e.subject).lower()
    ]
    if actionable_unread:
        skip_ok = False
        do_now.append(f"Почта: {len(actionable_unread)} важных непрочитанных")
        from .mail import _person_label_from_mail

        mail_bits = []
        for e in actionable_unread[:4]:
            subj = _strip_tags(e.subject).strip(" –—-\t")
            if subj.endswith("трансферу") or subj.endswith("контракту") or len(subj) < 8:
                label = _person_label_from_mail(save, e)
                if label and label != "?":
                    subj = f"{subj} – {label}" if subj else label
            mail_bits.append(subj[:70] or "?")
        recs.append(
            Recommendation(
                priority="high",
                category="now",
                title=f"Сейчас: почта ({len(actionable_unread)})",
                detail="; ".join(mail_bits),
                meta={"kind": "action", "area": "mail"},
            )
        )

    # Active offers
    if offers:
        skip_ok = False
        for o in offers[:3]:
            do_now.append(f"Оффер: {o.player_nick} ({o.buyer_team}↔{o.seller_team})")
        recs.append(
            Recommendation(
                priority="high",
                category="now",
                title=f"Сейчас: активные переговоры ({len(offers)})",
                detail="Открой «Трансферы» / почту — закрой или контри.",
                meta={"kind": "action", "area": "transfer"},
            )
        )

    # Staff transfer mails without SlotData offers (empty link names)
    staff_mails = [
        e
        for e in save.get_emails()
        if "staff:" in (e.subject or "") and "переговор" in _strip_tags(e.subject).lower()
    ]
    if staff_mails and not offers:
        skip_ok = False
        do_now.append(f"Письма по штату: {len(staff_mails)} — ответить в игре")

    # Sell candidates
    sell_bits = []
    for p in starters:
        v = evaluate_player(save, p)
        if v.verdict in ("SELL", "REPLACE"):
            ask = save.suggest_sell_fee(p)
            sell_bits.append(f"{p.nick} ({v.verdict}, цель fee ≥{ask:,})")
    if sell_bits and spend["mode"] in ("freeze", "careful"):
        do_now.append("Продать слабое звено → освободить кэш")
        recs.append(
            Recommendation(
                priority="high",
                category="now",
                title="Сейчас: продать / заменить",
                detail="; ".join(sell_bits[:3])
                + f". Бюджет покупок ~{spend['available']:,} — без продажи апгрейд не потянуть.",
                meta={"kind": "action", "area": "sell"},
            )
        )
    elif sell_bits:
        wait.append("Точечная продажа слабых — не срочно, если кэш ок")

    # Scout gap
    missing = _missing_tech_roles(starters)
    if missing and spend["mode"] != "freeze":
        if next_event and next_event["days"] <= 5:
            wait.append(
                f"Добор {', '.join(missing)} лучше после события "
                f"или только если не ломает основу"
            )
        else:
            do_now.append(f"Скаут: закрыть {', '.join(missing)}")
            recs.append(
                Recommendation(
                    priority="medium",
                    category="now",
                    title=f"Сейчас/скоро: скаут на {', '.join(missing)}",
                    detail="Смотри вкладку «Скаутинг» — цели с «вместо кого».",
                    meta={"kind": "action", "area": "scout"},
                )
            )

    # CFO
    staff = save.get_staff(team_only=True)
    if not any(s.staff_type & 64 for s in staff):
        do_now.append("Нанять CFO (CEO = вы, не менять)")
        recs.append(
            Recommendation(
                priority="medium",
                category="now",
                title="Сейчас: нанять CFO",
                detail="Финансовый директор отсутствует. CEO — это вы.",
                meta={"kind": "action", "area": "staff"},
            )
        )

    # Locked watchlist
    locked = [
        p
        for p in (save.get_player_by_nick(m.get("nick") or "") for m in recent_moves(12))
        if p and (p.transfer_locked or save.calendar_transfer_lock(p))
    ]
    if locked:
        wait.append(
            "Ждать лок: "
            + ", ".join(
                f"{p.nick} до {p.transfer_unlock.strftime('%d.%m') if p.transfer_unlock else '?'}"
                for p in locked[:3]
            )
        )

    # Skip verdict
    if next_event and next_event["days"] <= 3 and not do_now:
        recs.append(
            Recommendation(
                priority="high",
                category="now",
                title=f"Можно скип до: {next_event['title']}",
                detail=(
                    f"Через {next_event['days']} дн. критичное окно. "
                    "Срочных дел нет — skip day до регистрации/матча, не трогайте основу."
                ),
                meta={"kind": "skip", "until": next_event["title"], "days": next_event["days"]},
            )
        )
    elif skip_ok and not do_now:
        until = next_event["title"] if next_event else "следующего письма/матча"
        days = next_event["days"] if next_event else None
        recs.append(
            Recommendation(
                priority="medium",
                category="now",
                title="Можно скипнуть день",
                detail=(
                    f"Срочных действий нет. Skip до {until}"
                    + (f" (~{days} дн.)" if days is not None else "")
                    + ". "
                    + (" / ".join(wait) if wait else "Держите состав стабильным.")
                ),
                meta={"kind": "skip", "days": days},
            )
        )
    else:
        recs.append(
            Recommendation(
                priority="high",
                category="now",
                title="Не скипать — есть дела",
                detail=" → ".join(do_now[:6])
                + ("; потом: " + "; ".join(wait[:3]) if wait else ""),
                meta={"kind": "noskip", "actions": do_now},
            )
        )

    if wait:
        recs.append(
            Recommendation(
                priority="low",
                category="now",
                title="Подождать / не трогать",
                detail="; ".join(wait),
                meta={"kind": "wait"},
            )
        )

    # Market intel one-liner (not a wall of digests)
    moves = recent_moves(5)
    if moves:
        bits = [
            f"{m.get('nick')}: {m.get('from_team')}→{m.get('to_team')}"
            for m in moves
            if m.get("nick")
        ]
        recs.append(
            Recommendation(
                priority="low",
                category="now",
                title=f"Рынок (память): {len(moves)} свежих",
                detail=" · ".join(bits)
                + " — полная база в %LocalAppData%\\EMAssistant\\market_intel.json",
                meta={"kind": "market_brief"},
            )
        )

    return recs


def _upcoming_events(save: SaveGame) -> list[dict]:
    """Parse soft deadlines from mail bodies (registration in N days, etc.)."""
    cur = save.current_date
    if not cur:
        return []
    events: list[dict] = []
    for email in save.get_emails():
        subj = _strip_tags(email.subject)
        body = _strip_tags(email.body)
        text = f"{subj}\n{body}"
        low = text.lower()

        days = None
        m = re.search(
            r"(?:через|открывается через|через\s+)\s*(\d+)\s*дн",
            low,
        )
        if m:
            days = int(m.group(1))
        if days is None:
            m = re.search(r"(\d+)\s*дн\w*\s+(?:до|перед)", low)
            if m:
                days = int(m.group(1))
        if days is None:
            # date dd.mm.yyyy in future
            for dm in re.finditer(r"(\d{2})\.(\d{2})\.(\d{4})", text):
                try:
                    from datetime import datetime, timezone

                    dt = datetime(
                        int(dm.group(3)),
                        int(dm.group(2)),
                        int(dm.group(1)),
                        tzinfo=timezone.utc,
                    )
                    delta = (dt.date() - cur.date()).days
                    if 0 <= delta <= 60:
                        days = delta
                        break
                except ValueError:
                    pass

        interesting = any(
            k in low
            for k in (
                "турнир",
                "квалификац",
                "регистрац",
                "приглаш",
                "blas",
                "open",
                "major",
                "challenger",
            )
        )
        if days is None and not interesting:
            continue
        if days is None:
            continue

        title = subj if len(subj) < 70 else subj[:67] + "…"
        if not title or title.lower().startswith("сегодняшние"):
            # try extract event name from body first line with caps
            mname = re.search(r"\b([A-Z][A-Z0-9][A-Z0-9 \-]{3,40})\b", body)
            title = mname.group(1).strip() if mname else f"Событие через {days} дн."

        events.append(
            {
                "title": title,
                "days": days,
                "detail": body[:160].replace("\r", " ").strip(),
                "date": (cur + timedelta(days=days)).strftime("%d.%m.%Y"),
            }
        )

    events.sort(key=lambda e: e["days"])
    # dedupe by title
    seen: set[str] = set()
    out = []
    for e in events:
        if e["title"] in seen:
            continue
        seen.add(e["title"])
        out.append(e)
    return out[:6]
