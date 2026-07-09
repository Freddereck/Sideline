from __future__ import annotations

from typing import Any

from em_assistant.analyzers.budget import analyze_budget
from em_assistant.analyzers.chat import analyze_dialogues
from em_assistant.analyzers.form import analyze_form
from em_assistant.analyzers.mail import analyze_mail
from em_assistant.analyzers.match import analyze_last_loss, analyze_last_map
from em_assistant.analyzers.now import analyze_now
from em_assistant.analyzers.roster import analyze_roster
from em_assistant.analyzers.scout import analyze_scouting
from em_assistant.analyzers.sponsors import analyze_sponsors
from em_assistant.analyzers.staff import analyze_all_people_section, analyze_staff
from em_assistant.analyzers.tactics import analyze_map_pool
from em_assistant.analyzers.tournament import analyze_tournament_prep
from em_assistant.analyzers.transfer import analyze_transfers
from em_assistant.memory import ingest_market_from_save, recent_moves
from em_assistant.models import Recommendation
from em_assistant.save_loader import SaveGame, role_name
from em_assistant.staff_types import staff_role_name


def _rec_dict(rec: Recommendation) -> dict[str, Any]:
    return {
        "priority": rec.priority,
        "category": rec.category,
        "title": rec.title,
        "detail": rec.detail,
        "meta": rec.meta or {},
    }


def build_dashboard(save: SaveGame, *, include_match: bool = False) -> dict[str, Any]:
    roster = save.get_roster()
    staff = save.get_staff(team_only=True)
    maps = save.iter_map_results()
    last_map = maps[-1] if maps else None
    snap = save.get_budget_snapshot()

    market_stats = {"added": 0, "updated": 0, "total": 0}
    try:
        market_stats = ingest_market_from_save(save)
    except Exception:
        pass

    match_recs: list[Recommendation] = []
    if include_match and last_map:
        match_recs = analyze_last_map(save) if last_map.won else analyze_last_loss(save)
    form_recs = analyze_form(save)

    return {
        "ok": True,
        "team": save.display_team,
        "tag": save.team_tag,
        "manager": save.manager_name,
        "slot": save.slot_id,
        "date": save.current_date.isoformat() if save.current_date else None,
        "budget": snap.cash,
        "budget_detail": {
            "cash": snap.cash,
            "total_income": snap.total_income,
            "total_expense": snap.total_expense,
            "expense_salaries": snap.expense_salaries,
            "expense_marketing": snap.expense_marketing,
            "expense_operating": snap.expense_operating,
            "expense_transfers": snap.expense_transfers,
            "monthly_salaries": snap.monthly_salaries,
            "month_income": snap.month_income,
            "month_expense": snap.month_expense,
            "starting_capital": snap.starting_capital,
        },
        "hints": save.upcoming_hints(),
        "days_since_match": save.days_since_last_map(),
        "mail_fp": save.mail_fingerprint(),
        "map_count": len(maps),
        "unread_mail": sum(1 for e in save.get_emails() if not e.is_read),
        "pending_chats": len(save.get_pending_dialogues()),
        "market_intel": {
            "total": market_stats.get("total", 0),
            "added": market_stats.get("added", 0),
            "recent": [
                {
                    "nick": m.get("nick"),
                    "kind": m.get("kind"),
                    "from": m.get("from_team"),
                    "to": m.get("to_team"),
                    "fee": m.get("fee"),
                    "salary": m.get("salary"),
                }
                for m in recent_moves(10)
            ],
        },
        "team_power": round(save.team_power(), 1),
        "last_map": None
        if not last_map
        else {
            "name": last_map.map_name,
            "won": last_map.won,
            "score": f"{last_map.rounds_won}-{last_map.rounds_lost}",
            "opponent": last_map.opponent,
            "date": last_map.date.isoformat() if last_map.date else None,
        },
        "roster": [
            {
                "nick": p.nick,
                "role": p.role_label,
                "role_id": p.role,
                "secondary_role": p.secondary_role,
                "is_igl": p.is_igl,
                "skill": round(p.skill, 1),
                "overall": round(p.overall, 1),
                "morale": p.morale,
                "salary": p.salary,
                "market_value": p.market_value,
                "country": p.country,
                "status": p.status_name,
                "language": round(p.language_skill, 1),
                "slot": "основа" if p.is_starter else ("запас" if p.is_bench else "состав"),
                "is_starter": p.is_starter,
                "is_bench": p.is_bench,
                "transfer_locked": p.transfer_locked,
                "transfer_unlock": p.transfer_unlock.isoformat() if p.transfer_unlock else None,
                "contract_end": p.contract_end.isoformat() if p.contract_end else None,
                "contract_days_left": _contract_days_left(save, p),
            }
            for p in roster
        ],
        "staff": [
            {
                "uid": s.uid,
                "name": s.display_name,
                "role": staff_role_name(s.staff_type),
                "overall": s.overall,
                "country": s.country,
                "nick": s.nick,
            }
            for s in sorted(staff, key=lambda x: x.overall, reverse=True)
        ],
        "sponsors": [
            {
                "sid": sp.sid,
                "name": sp.name,
                "type": sp.type_name,
                "prestige": sp.prestige,
                "active_cash": sp.active_cash,
                "max_cash": sp.max_cash,
                "chance": save.estimate_sponsor_accept_chance(sp),
                "is_ours": sp.is_ours,
            }
            for sp in save.get_sponsors(ours_only=True)
        ],
        "sections": {
            "overview": [_rec_dict(r) for r in _overview_recs(save, last_map, form_recs)],
            "now": [_rec_dict(r) for r in analyze_now(save)],
            "roster": [_rec_dict(r) for r in analyze_roster(save)],
            "mail": [_rec_dict(r) for r in analyze_mail(save)],
            "chat": [_rec_dict(r) for r in analyze_dialogues(save)],
            "scout": [_rec_dict(r) for r in analyze_scouting(save)],
            "staff": [_rec_dict(r) for r in analyze_staff(save)],
            "transfer": [_rec_dict(r) for r in analyze_transfers(save)],
            "budget": [_rec_dict(r) for r in analyze_budget(save)],
            "sponsors": [_rec_dict(r) for r in analyze_sponsors(save)],
            "tactics": [_rec_dict(r) for r in analyze_map_pool(save)],
            "tournament": [_rec_dict(r) for r in analyze_tournament_prep(save)],
            "match": [_rec_dict(r) for r in match_recs],
            "form": [_rec_dict(r) for r in form_recs],
        },
    }


def _contract_days_left(save: SaveGame, player) -> int | None:
    if not save.current_date or not player.contract_end:
        return None
    return (player.contract_end.date() - save.current_date.date()).days


def _overview_recs(
    save: SaveGame,
    last_map,
    form_recs: list[Recommendation] | None = None,
) -> list[Recommendation]:
    recs: list[Recommendation] = []
    for hint in save.upcoming_hints():
        recs.append(
            Recommendation(
                priority="low",
                category="overview",
                title=hint,
                detail="",
            )
        )
    if last_map:
        result = "Победа" if last_map.won else "Поражение"
        recs.append(
            Recommendation(
                priority="medium" if not last_map.won else "low",
                category="overview",
                title=f"Последний матч: {result} {last_map.rounds_won}-{last_map.rounds_lost}",
                detail=f"{last_map.map_name} vs {last_map.opponent}. Открой вкладку «Матч» только если нужна детализация.",
            )
        )
    unread = sum(1 for e in save.get_emails() if not e.is_read)
    if unread:
        recs.append(
            Recommendation(
                priority="high",
                category="overview",
                title=f"Почта: {unread} непрочитанных",
                detail="Проверь вкладку «Почта» — там контракты, турниры, трансфер-новости и скаут-отчёты.",
            )
        )
    pending = save.get_pending_dialogues()
    if pending:
        recs.append(
            Recommendation(
                priority="high",
                category="overview",
                title=f"Разговор: {pending[0].person_name} ждёт ответа",
                detail=(
                    f"«{pending[0].text[:120]}» — открой вкладку «Чат» "
                    f"({len(pending)} диалог(ов))."
                ),
            )
        )
    roster = save.get_roster()
    contract_rows = [
        (_contract_days_left(save, player), player)
        for player in roster
        if player.contract_end and _contract_days_left(save, player) is not None
    ]
    contract_rows.sort(key=lambda row: row[0] if row[0] is not None else 999999)
    expiring = [(days, p) for days, p in contract_rows if days is not None and days <= 90]
    if expiring:
        urgent = sum(1 for days, _ in expiring if days is not None and days <= 45)
        recs.append(
            Recommendation(
                priority="high" if urgent else "medium",
                category="overview",
                title=f"Контракты: {len(expiring)} истекают за 90 дн.",
                detail="Открой вкладку «Состав» — там продлить / продать / искать замену.",
            )
        )
    elif contract_rows:
        days, player = contract_rows[0]
        recs.append(
            Recommendation(
                priority="low",
                category="overview",
                title=f"Контракты: ближайший через {days} дн.",
                detail=f"{player.nick} до {player.contract_end.strftime('%d.%m.%Y')}.",
            )
        )
    high_form = [rec for rec in (form_recs or []) if rec.priority == "high"]
    # Don't spam overview with form rotation — maps tab already has it
    if False and high_form:
        recs.append(
            Recommendation(
                priority="high",
                category="overview",
                title=f"Форма: {high_form[0].title}",
                detail="Открой вкладку «Карты» — там форма, map pool и подготовка к турниру.",
            )
        )
    recs.extend(analyze_all_people_section(save))
    snap = save.get_budget_snapshot()
    if snap.cash < snap.monthly_salaries * 3:
        recs.append(
            Recommendation(
                priority="high",
                category="overview",
                title="Баланс ниже 3× ФОТ",
                detail="Открой вкладку «Бюджет» — куда резать и куда вкладывать.",
            )
        )
    return recs
