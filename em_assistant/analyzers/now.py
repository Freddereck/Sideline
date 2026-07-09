from __future__ import annotations

import re
from datetime import timedelta

from ..memory import recent_moves, media_rejection_count
from ..models import Recommendation
from ..save_loader import SaveGame
from .person_eval import evaluate_player, evaluate_staff_member
from .player_eval import pick_weakest_roster_player, score_player
from .scout import _missing_tech_roles


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "")


def _latest_contract_body(save: SaveGame, person_key: str, label: str) -> str:
    """Newest contract-thread body for this person (for accept/walk phrases)."""
    needle = (label or "").lower()
    key = (person_key or "").lower()
    best = None
    best_ts = -1.0
    for email in save.get_emails():
        subj = _strip_tags(email.subject)
        if "контракт" not in subj.lower():
            continue
        raw = (email.subject or "") + "\n" + (email.body or "")
        hit = False
        if needle and needle in _strip_tags(raw).lower():
            hit = True
        if key and key in raw.lower():
            hit = True
        if not hit:
            continue
        ts = email.date.timestamp() if email.date else 0.0
        if ts >= best_ts:
            best_ts = ts
            best = email.body or ""
    return _strip_tags(best or "")


def _contract_action_line(save: SaveGame, offer) -> str:
    """One clear verb for an active contract offer."""
    from .mail import _contract_accepted, _contract_walked_away

    person = save.get_staff_by_uid(offer.person_key) or save.get_player_by_uid(
        offer.person_key
    ) or save.get_player_by_nick(offer.person_key)
    label = (
        person.display_name
        if person and hasattr(person, "display_name")
        else (person.nick if person else offer.person_key[:8])
    )
    if person and getattr(person, "retired", False):
        return f"{label}: ОТКАЗАТЬ (завершил карьеру) — ищите другого"

    ask = offer.counter_salary or offer.salary
    months = offer.months
    body = _latest_contract_body(save, offer.person_key, label)
    if _contract_walked_away(body):
        return f"{label}: СОРВАНО — новый оффер или другой игрок"
    if _contract_accepted(body):
        return (
            f"{label}: ПОДТВЕРДИТЬ в письме ({ask:,}/{months}м) — игрок уже согласен"
        )

    snap = save.get_budget_snapshot()
    fot = snap.monthly_salaries or 1
    share = ask / max(fot, 1)
    mid = int((offer.salary + ask) / 2) if offer.salary and ask > offer.salary else int(ask * 0.75)

    if ask >= fot * 0.9:
        return f"{label}: ОТКАЗАТЬ (ЗП {ask:,}/{months}м ≈ весь ФОТ)"
    if ask >= fot * 0.5 or (offer.counter_salary and offer.counter_salary > offer.salary):
        return f"{label}: КОНТР ~{mid:,}/{max(months, 18)}м (их {ask:,})"
    if offer.we_initiated and not offer.counter_salary and offer.negotiation_round <= 1:
        return f"{label}: ЖДАТЬ ОТВЕТА (наш {ask:,}/{months}м)"
    return f"{label}: ПРИНЯТЬ ({ask:,}/{months}м, {share:.0%} ФОТ)"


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

    do_now: list[str] = []
    wait: list[str] = []
    skip_ok = True
    urgent_recs: list[Recommendation] = []

    # Chat
    if pending:
        skip_ok = False
        names = ", ".join(m.person_name for m in pending[:3])
        do_now.append(f"Чат: {names}")
        urgent_recs.append(
            Recommendation(
                priority="high",
                category="now",
                title=f"Сейчас: чат ({len(pending)})",
                detail=f"Ждут ответа: {names}. Вкладка «Чат».",
                meta={"kind": "action", "area": "chat"},
            )
        )

    # Active contracts FIRST — confirm / counter beats tournament horizon
    active_contracts = [o for o in save.get_contract_offers() if o.is_active]
    if active_contracts:
        skip_ok = False
        lines = [_contract_action_line(save, o) for o in active_contracts[:4]]
        do_now.append("Контракты: " + "; ".join(lines[:2]))
        urgent_recs.append(
            Recommendation(
                priority="high",
                category="now",
                title=f"Сейчас: контракты ({len(active_contracts)})",
                detail=" | ".join(lines),
                meta={"kind": "action", "area": "contract", "lines": lines},
            )
        )

    # Active transfer offers
    if offers:
        skip_ok = False
        for o in offers[:3]:
            do_now.append(f"Трансфер: {o.player_nick}")
        urgent_recs.append(
            Recommendation(
                priority="high",
                category="now",
                title=f"Сейчас: трансферы ({len(offers)})",
                detail="Закройте или контрите в «Трансферы» / почте.",
                meta={"kind": "action", "area": "transfer"},
            )
        )

    # Unread actionable mail
    actionable_unread = [
        e
        for e in unread
        if e.attach_type in (0, 4, 9)
        or "переговор" in _strip_tags(e.subject).lower()
        or "контракт" in _strip_tags(e.subject).lower()
        or "турнир" in _strip_tags(e.subject).lower()
        or "квалификац" in _strip_tags(e.subject).lower()
        or "спонсор" in _strip_tags(e.subject).lower()
    ]
    if actionable_unread:
        skip_ok = False
        do_now.append(f"Почта ×{len(actionable_unread)}")
        from .mail import _person_label_from_mail

        mail_bits = []
        for e in actionable_unread[:4]:
            subj = _strip_tags(e.subject).strip(" –—-\t")
            low = subj.lower()
            if "скаут" in low:
                from .mail import _analyze_scout_email

                scout_recs = _analyze_scout_email(save, e, roster)
                if scout_recs:
                    mail_bits.append(scout_recs[0].title[:90])
                    continue
            if (
                subj.endswith("трансферу")
                or "трансферу –" in low
                or "трансферу -" in low
                or subj.endswith("контракту")
                or len(subj) < 12
            ):
                label = _person_label_from_mail(save, e)
                if label and label != "?":
                    if "трансферу" in low and label.lower() not in low:
                        subj = f"Переговоры по трансферу – {label}"
                    elif "контракту" in low and label.lower() not in low:
                        subj = f"Переговоры по контракту – {label}"
                    else:
                        subj = f"{subj} – {label}" if subj else label
            mail_bits.append(subj[:70] or "?")
        detail = "; ".join(mail_bits)
        for e in actionable_unread[:2]:
            if "скаут" in _strip_tags(e.subject).lower():
                from .mail import _analyze_scout_email

                scout_recs = _analyze_scout_email(save, e, roster)
                if scout_recs and scout_recs[0].detail:
                    detail = scout_recs[0].title + " · " + scout_recs[0].detail[:160]
                break
        urgent_recs.append(
            Recommendation(
                priority="high",
                category="now",
                title=f"Сейчас: почта ({len(actionable_unread)})",
                detail=detail + " — вкладка «Почта».",
                meta={"kind": "action", "area": "mail"},
            )
        )

    # Horizon AFTER urgent actions — context only, never the lead when something is pending
    events = _upcoming_events(save)
    next_event = events[0] if events else None
    if next_event:
        days = next_event["days"]
        if do_now:
            # Soft context: don't scream over REFLEX confirm / transfers
            recs.append(
                Recommendation(
                    priority="low",
                    category="now",
                    title=f"Потом: {next_event['title']} · через {days} дн.",
                    detail="Сначала закройте дела выше, потом турнир/регистрация.",
                    meta={"kind": "horizon", **next_event},
                )
            )
        else:
            recs.append(
                Recommendation(
                    priority="high" if days <= 7 else "medium",
                    category="now",
                    title=f"Горизонт: {next_event['title']} · через {days} дн.",
                    detail=(
                        f"{next_event['detail'][:120]} "
                        + (
                            "До события: 1–2 точечных действия, основу не ломать."
                            if days <= 10
                            else "Дальнее событие — спокойно закрывайте штат/рынок."
                        )
                    ),
                    meta={"kind": "horizon", **next_event},
                )
            )
    elif not do_now:
        recs.append(
            Recommendation(
                priority="low",
                category="now",
                title="Горизонт: явного дедлайна в почте нет",
                detail="Можно закрывать текущие задачи или скипнуть день.",
                meta={"kind": "horizon", "days": None},
            )
        )

    # Urgent cards lead the tab
    recs[0:0] = urgent_recs

    # Sell candidates
    sell_bits = []
    for p in starters:
        v = evaluate_player(save, p)
        if v.verdict in ("SELL", "REPLACE"):
            ask = save.suggest_sell_fee(p)
            sell_bits.append(f"{p.nick} ({v.verdict}, fee ≥{ask:,})")
    if sell_bits and spend["mode"] in ("freeze", "careful"):
        do_now.append("Продать слабых → кэш на покупку")
        recs.append(
            Recommendation(
                priority="high",
                category="now",
                title="Сейчас: продать / заменить",
                detail="; ".join(sell_bits[:3])
                + f". Свободно на покупки ~{spend['available']:,}.",
                meta={"kind": "action", "area": "sell"},
            )
        )
    elif sell_bits:
        wait.append("Продажа слабых — не срочно")

    # Scout gap
    missing = _missing_tech_roles(starters)
    if missing and spend["mode"] != "freeze":
        if next_event and next_event["days"] <= 5:
            wait.append(f"Добор {', '.join(missing)} — после события или точечно")
        else:
            do_now.append(f"Скаут: {', '.join(missing)}")
            recs.append(
                Recommendation(
                    priority="medium",
                    category="now",
                    title=f"Скаут: закрыть {', '.join(missing)}",
                    detail="Один лучший кандидат на слот — вкладка «Скаутинг».",
                    meta={"kind": "action", "area": "scout"},
                )
            )

    # CFO / psychologist
    from .person_eval import format_hire_shortlist, recommend_staff_hire

    staff = save.get_staff(team_only=True)
    if not any(s.staff_type & 64 for s in staff):
        picks = recommend_staff_hire(save, 64, min_ovr=70, limit=2)
        do_now.append("Нанять CFO")
        recs.append(
            Recommendation(
                priority="medium",
                category="now",
                title="Сейчас: нанять CFO",
                detail=f"Кого: {format_hire_shortlist(picks, staff_type=64, limit=2)}.",
                meta={"kind": "action", "area": "staff"},
            )
        )
    if not any(s.staff_type & 8 for s in staff):
        weak = [
            p
            for p in roster
            if p.status <= 3 or p.physical_status in (0, 1)
        ]
        if weak:
            prefer = list({p.country for p in weak if p.country})[:3]
            picks = recommend_staff_hire(
                save, 8, min_ovr=65, prefer_countries=prefer, limit=2
            )
            do_now.append("Нанять психолога")
            recs.append(
                Recommendation(
                    priority="high",
                    category="now",
                    title="Сейчас: психолог (мораль)",
                    detail=(
                        f"Проблемные: {', '.join(p.nick for p in weak[:3])}. "
                        f"Кого: {format_hire_shortlist(picks, staff_type=8, limit=2)}."
                    ),
                    meta={"kind": "action", "area": "staff"},
                )
            )

    # Media / PR path for Tier B+ sponsors
    media_n = media_rejection_count()
    has_pr = any(s.staff_type & 32 for s in staff)
    if media_n >= 2 or (media_n >= 1 and not has_pr):
        pr_line = ""
        if not has_pr:
            picks = recommend_staff_hire(save, 32, min_ovr=70, limit=2)
            pr_line = f" Наймите PR: {format_hire_shortlist(picks, staff_type=32, limit=2)}."
        else:
            pr_line = " PR есть — крутите медиа-KPI текущих спонсоров и результаты."
        wait.append("Tier B+ спонсоры — после роста медиа")
        recs.append(
            Recommendation(
                priority="medium",
                category="now",
                title=f"Медиа для Tier B+: {media_n} отказ(ов)",
                detail=(
                    "Спонсоры режут по охвату/PR."
                    + pr_line
                    + " Пока берите C–D; B+ позже."
                ),
                meta={"kind": "action", "area": "sponsor_media", "count": media_n},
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
            "Лок: "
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
                detail=f"Через {next_event['days']} дн. Срочных дел нет — skip, основу не трогать.",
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
                    f"Срочного нет. Skip до {until}"
                    + (f" (~{days} дн.)" if days is not None else "")
                    + ". "
                    + (" / ".join(wait) if wait else "Состав стабильный.")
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
                detail=" → ".join(do_now[:5])
                + ("; потом: " + "; ".join(wait[:2]) if wait else ""),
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
                title=f"Рынок: {len(moves)} свежих",
                detail=" · ".join(bits),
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
