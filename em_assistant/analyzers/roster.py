from __future__ import annotations

from collections import Counter

from ..models import PlayerProfile, Recommendation
from ..save_loader import SaveGame, role_name
from .person_eval import evaluate_player
from .player_eval import score_player


def analyze_roster(save: SaveGame) -> list[Recommendation]:
    roster = save.get_roster()
    if not roster:
        return [
            Recommendation(
                priority="medium",
                category="roster",
                title="Состав пуст",
                detail="Не удалось прочитать игроков команды из сейва.",
            )
        ]

    starters = [p for p in roster if p.is_starter] or roster[:5]
    bench = [p for p in roster if p.is_bench or p not in starters]
    verdicts = [evaluate_player(save, p) for p in roster]
    avg = sum(v.score for v in verdicts) / len(verdicts)
    our_power = save.team_power()
    snap = save.get_budget_snapshot()

    role_counts = Counter(p.role_label for p in starters)
    from .scout import _missing_specialties

    missing = _missing_specialties(starters)

    # --- Team overview (structured, not one wall of text) ---
    roles_line = ", ".join(
        f"{label}×{c}" for label, c in sorted(role_counts.items())
    )
    overview_lines = [
        f"Команда: {save.display_team} ({save.team_tag})",
        f"Основа: {len(starters)} · Запас: {len(bench)} · Сила основы: ~{our_power:.0f}",
        f"Средняя оценка: {avg:.1f} · Баланс: {snap.cash:,} · ФОТ: ~{snap.monthly_salaries:,}/мес",
        f"Роли в основе: {roles_line or '—'}",
    ]
    if missing:
        overview_lines.append(f"Дыры в ролях: {', '.join(missing)}")
    else:
        overview_lines.append("Ролевой каркас закрыт.")

    recs: list[Recommendation] = [
        Recommendation(
            priority="high",
            category="roster",
            title="Обзор команды",
            detail="\n".join(overview_lines),
            meta={"kind": "summary", "power": round(our_power, 1), "avg": round(avg, 1)},
        )
    ]

    contract_rec = _contract_calendar_rec(save, roster, verdicts)
    if contract_rec:
        recs.append(contract_rec)

    # Improvement plan
    plan: list[str] = []
    weak_v = min(verdicts, key=lambda v: v.score) if verdicts else None
    if missing:
        plan.append(f"1) Закрыть роли: {', '.join(missing)} (скаутинг / трансфер).")
    if weak_v and weak_v.meta.get("slot") == "основа" and weak_v.verdict in (
        "REPLACE",
        "SELL",
    ):
        plan.append(f"2) Заменить слабое звено основы: {weak_v.name} ({weak_v.role}).")
    low_morale = [v for v in verdicts if (v.meta.get("morale") or 50) < 30]
    if low_morale:
        plan.append(
            "3) Мораль: "
            + ", ".join(v.name for v in low_morale[:3])
            + " — психолог / отдых / игровое время."
        )
    if bench and starters:
        best_bench = max(bench, key=lambda p: score_player(p, roster)[0])
        weak_start = min(starters, key=lambda p: score_player(p, roster)[0])
        if score_player(best_bench, roster)[0] > score_player(weak_start, roster)[0] + 3:
            plan.append(
                f"4) Ротация без трансфера: {best_bench.nick} → основа вместо {weak_start.nick}."
            )
    endu_weak = [
        p
        for p in starters
        if p.map_skills.get(19, 99) < 7
    ]
    if endu_weak:
        plan.append(
            "5) Выносливость: "
            + ", ".join(p.nick for p in endu_weak[:3])
            + " — физио / снизить нагрузку."
        )
    if not plan:
        plan.append("Состав стабилен — точечный апгрейд роли и спонсоры.")

    recs.append(
        Recommendation(
            priority="high",
            category="roster",
            title="Как улучшить",
            detail="\n".join(plan),
            meta={"kind": "plan"},
        )
    )

    leaders = _leadership_ranking(roster)
    if leaders:
        best = leaders[0]
        lines = [
            f"{i+1}) {p.nick} — {p.role_label}, L={score:.0f}, "
            f"sk{p.skill:.0f}, м{p.morale}, TW{p.language_skill:.0f}"
            for i, (score, p) in enumerate(leaders[:3])
        ]
        recs.append(
            Recommendation(
                priority="medium",
                category="roster",
                title=f"Лидер: {best[1].nick}",
                detail=(
                    f"{'Уже IGL.' if best[1].role == 4 else 'Кандидат в IGL / голос основы.'}\n"
                    + "\n".join(lines)
                ),
                meta={"kind": "leadership", "nick": best[1].nick, "score": round(best[0], 1)},
            )
        )

    countries = [p.country for p in starters if p.country]
    langs = [p.language_skill for p in starters]
    if countries:
        top_country, n = Counter(countries).most_common(1)[0]
        share = n / len(countries)
        avg_lang = sum(langs) / len(langs) if langs else 0
        if share < 0.4 or avg_lang < 8:
            recs.append(
                Recommendation(
                    priority="high",
                    category="roster",
                    title="Сплочённость основы слабая",
                    detail=(
                        f"Ядро: {top_country} ({share:.0%}), средний Teamwork {avg_lang:.1f}.\n"
                        "При трансферах — земляки / высокий TW / низкий Conflict."
                    ),
                )
            )
        else:
            recs.append(
                Recommendation(
                    priority="low",
                    category="roster",
                    title=f"Химия: {top_country} ({share:.0%})",
                    detail=f"Teamwork основы ~{avg_lang:.1f}. Ядро лучше не ломать.",
                )
            )

    if bench and starters:
        best_bench = max(bench, key=lambda p: score_player(p, roster)[0])
        weak_start = min(starters, key=lambda p: score_player(p, roster)[0])
        if score_player(best_bench, roster)[0] > score_player(weak_start, roster)[0] + 3:
            recs.append(
                Recommendation(
                    priority="high",
                    category="roster",
                    title=f"Ротация: {best_bench.nick} > {weak_start.nick}",
                    detail=(
                        f"Запас сильнее слабого стартера.\n"
                        f"Поставьте {best_bench.nick} в основу вместо {weak_start.nick}."
                    ),
                )
            )

    # Per-player cards (short, structured for overlay)
    for verdict in sorted(verdicts, key=lambda v: (-(1 if v.meta.get("slot") == "основа" else 0), v.score)):
        slot = verdict.meta.get("slot", "")
        reasons = verdict.reasons[:4]
        actions = verdict.actions[:3]
        detail_parts = [
            f"Вердикт: {verdict.verdict}",
            f"Оценка: {verdict.score:.1f} · {verdict.role} · {slot}",
            f"Мораль: {verdict.meta.get('morale', '?')} · {verdict.meta.get('status', '')}",
        ]
        if reasons:
            detail_parts.append("Почему:\n- " + "\n- ".join(reasons))
        if actions:
            detail_parts.append("Что делать:\n- " + "\n- ".join(actions))
        recs.append(
            Recommendation(
                priority=verdict.priority,
                category="roster",
                title=f"{verdict.name} · {verdict.verdict}",
                detail="\n".join(detail_parts),
                meta={
                    "kind": "player",
                    "nick": verdict.name,
                    "role": verdict.role,
                    "score": verdict.score,
                    "verdict": verdict.verdict,
                    "keep": verdict.verdict in ("KEEP", "TRAIN"),
                    "morale": verdict.meta.get("morale"),
                    "status": verdict.meta.get("status"),
                    "slot": slot,
                    "is_bench": slot == "запас",
                    "is_starter": slot == "основа",
                },
            )
        )

    standings = save.get_team_standings(5)
    if standings:
        lines = [
            f"• {t.tag} — рейтинг {t.rating}, сила ~{save.team_power(t.tag):.0f}"
            for t in standings
            if t.tag != save.team_tag
        ][:4]
        recs.append(
            Recommendation(
                priority="medium",
                category="roster",
                title=f"Vs топ мира (мы ~{our_power:.0f})",
                detail="\n".join(lines),
            )
        )
    return recs


def _contract_calendar_rec(save: SaveGame, roster: list[PlayerProfile], verdicts: list) -> Recommendation | None:
    cur = save.current_date
    if not cur:
        return None

    verdict_by_nick = {v.name: v for v in verdicts}
    rows: list[tuple[int, PlayerProfile, object]] = []
    for player in roster:
        if not player.contract_end:
            continue
        days_left = (player.contract_end.date() - cur.date()).days
        verdict = verdict_by_nick.get(player.nick)
        rows.append((days_left, player, verdict))
    if not rows:
        return None

    rows.sort(key=lambda row: row[0])
    expiring = [row for row in rows if row[0] <= 90]
    if not expiring:
        days_left, player, _ = rows[0]
        return Recommendation(
            priority="low",
            category="roster",
            title=f"Контракты: ближайший через {days_left} дн.",
            detail=(
                f"{player.nick} до {player.contract_end.strftime('%d.%m.%Y')}. "
                "Срочных продлений в ближайшие 90 дней нет."
            ),
            meta={
                "kind": "contracts",
                "count_90": 0,
                "nearest": player.nick,
                "days_left": days_left,
            },
        )

    avg_score = (
        sum(float(v.score) for v in verdicts) / len(verdicts)
        if verdicts
        else 0.0
    )
    lines: list[str] = []
    meta_rows: list[dict] = []
    for days_left, player, verdict in expiring[:6]:
        action = _contract_action(player, verdict, avg_score, days_left)
        when = "истёк" if days_left < 0 else f"{days_left} дн."
        date = player.contract_end.strftime("%d.%m.%Y")
        score = float(verdict.score) if verdict else 0.0
        lines.append(
            f"{player.nick}: {when} ({date}) — {action}; оценка {score:.1f}, ЗП {player.salary:,}."
        )
        meta_rows.append(
            {
                "nick": player.nick,
                "days_left": days_left,
                "contract_end": player.contract_end.isoformat(),
                "action": action,
                "score": round(score, 1),
            }
        )

    high_count = sum(1 for days_left, _, _ in expiring if days_left <= 45)
    return Recommendation(
        priority="high" if high_count else "medium",
        category="roster",
        title=f"Контракты: {len(expiring)} истекают за 90 дн.",
        detail="\n".join(lines),
        meta={"kind": "contracts", "count_90": len(expiring), "players": meta_rows},
    )


def _contract_action(player: PlayerProfile, verdict, avg_score: float, days_left: int) -> str:
    if verdict and verdict.verdict in ("KEEP", "RENEGOTIATE"):
        return "продлить"
    if verdict and verdict.verdict == "SELL":
        return "продать до дедлайна" if days_left > 20 else "искать замену"
    if verdict and verdict.verdict == "REPLACE":
        return "искать замену"
    if verdict and float(verdict.score) >= avg_score:
        return "продлить"
    if player.is_starter:
        return "искать замену"
    return "продать / отпустить"


def _leadership_ranking(roster: list) -> list[tuple[float, object]]:
    scored: list[tuple[float, object]] = []
    for p in roster:
        lead_attr = p.map_skills.get(5, 0.0)
        score = (
            p.skill * 0.35
            + p.morale * 0.25
            + p.language_skill * 1.2
            + lead_attr * 1.5
            + (18.0 if p.role == 4 else 0.0)
            + (6.0 if p.is_starter else 0.0)
            - (12.0 if p.status <= 3 or p.physical_status in (0, 1) else 0.0)
            - (8.0 if p.morale < 40 else 0.0)
        )
        scored.append((score, p))
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored
