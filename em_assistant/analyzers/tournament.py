from __future__ import annotations

from typing import Any

from ..models import PlayerProfile, Recommendation, TransferOffer
from ..save_loader import SaveGame, role_name
from ..staff_types import staff_role_name
from .player_eval import A_ENDURANCE, score_player
from .tactics import map_pool_pick_veto

STAFF_READY_THRESHOLD = 55.0
COACH_BIT = 1
ANALYST_BIT = 16
PROTECT_STATUSES = {1, 2, 5}  # Болен, травмирован, устал


def _endurance(player: PlayerProfile) -> float:
    return float(player.map_skills.get(A_ENDURANCE, 0.0))


def _map_meta(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "name": row["name"],
            "map_index": row["map_index"],
            "maps": row["maps"],
            "avg_adr": row["avg_adr"],
            "winrate": row["winrate"],
        }
        for row in rows
    ]


def _format_map(row: dict[str, Any]) -> str:
    return f"{row['name']} ADR {row['avg_adr']:.1f}, WR {row['winrate'] * 100:.0f}%"


def _map_pool_note(save: SaveGame) -> tuple[str, dict[str, Any]]:
    rows, best, worst = map_pool_pick_veto(save)
    if not rows:
        return (
            "Карты: статистики MapStats нет — сыграйте карты, затем появятся пик/бан по ADR.",
            {"maps": [], "pick": [], "veto": []},
        )

    pick = ", ".join(str(row["name"]) for row in best)
    veto = ", ".join(str(row["name"]) for row in worst) if worst else "нет уверенного бана"
    best_text = "; ".join(_format_map(row) for row in best)
    worst_text = "; ".join(_format_map(row) for row in worst) if worst else "выборка мала"
    return (
        f"Карты: пикать {pick}; банить {veto}. Топ: {best_text}. Слабые: {worst_text}.",
        {
            "maps": _map_meta(rows),
            "pick": [row["name"] for row in best],
            "veto": [row["name"] for row in worst],
        },
    )


def _best_replacement(
    starter: PlayerProfile,
    bench: list[PlayerProfile],
    roster: list[PlayerProfile],
) -> tuple[float, PlayerProfile] | None:
    if not bench:
        return None
    scored = [
        (score_player(player, roster, target_role=starter.role)[0], player)
        for player in bench
    ]
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0] if scored else None


def _lineup_note(save: SaveGame) -> tuple[str, dict[str, Any], bool]:
    roster = save.get_roster()
    starters = save.get_starters()
    bench = save.get_bench()
    if not starters:
        return (
            "Состав: основа не найдена в сейве — проверьте пятёрку перед регистрацией.",
            {"starters": [], "bench": [], "protect": []},
            True,
        )

    starter_scores = [(score_player(player, roster)[0], player) for player in starters]
    starter_scores.sort(key=lambda item: item[0], reverse=True)
    bench_scores = [(score_player(player, roster)[0], player) for player in bench]
    bench_scores.sort(key=lambda item: item[0], reverse=True)

    protect_lines: list[str] = []
    protect_meta: list[dict[str, Any]] = []
    for score, player in starter_scores:
        endurance = _endurance(player)
        must_protect = player.status in PROTECT_STATUSES or (0 < endurance < 7)
        if not must_protect:
            continue
        reason = player.status_name
        if 0 < endurance < 7:
            reason += f", END {endurance:.0f}"
        replacement = _best_replacement(player, bench, roster)
        repl_text = "замены близко нет"
        repl_meta: dict[str, Any] | None = None
        if replacement:
            repl_score, repl = replacement
            repl_text = (
                f"можно {repl.nick} ({role_name(repl.role)}, score {repl_score:.1f}) "
                f"вместо {player.nick} ({score:.1f})"
            )
            repl_meta = {"nick": repl.nick, "score": round(repl_score, 1)}
        protect_lines.append(f"беречь {player.nick}: {reason}; {repl_text}")
        protect_meta.append(
            {
                "nick": player.nick,
                "status": player.status_name,
                "endurance": round(endurance, 1),
                "score": round(score, 1),
                "replacement": repl_meta,
            }
        )

    top_starters = ", ".join(
        f"{player.nick} {score:.1f}" for score, player in starter_scores[:5]
    )
    note = f"Состав: основа по score — {top_starters}."
    if protect_lines:
        note += " " + " ".join(protect_lines[:3]) + "."
    elif bench_scores:
        weak_score, weak_starter = min(starter_scores, key=lambda item: item[0])
        best_bench_score, best_bench = bench_scores[0]
        if best_bench_score > weak_score + 2:
            note += (
                f" Ротация: {best_bench.nick} ({best_bench_score:.1f}) "
                f"сильнее слабого стартера {weak_starter.nick} ({weak_score:.1f})."
            )
        else:
            note += (
                f" Запас: лучший {best_bench.nick} {best_bench_score:.1f}, "
                f"слабейший стартер {weak_starter.nick} {weak_score:.1f} — основу не ломать."
            )
    else:
        note += " Запаса нет — не рискуйте статусами Болен/Травмирован/Устал."

    return (
        note,
        {
            "starters": [
                {"nick": player.nick, "score": round(score, 1)}
                for score, player in starter_scores
            ],
            "bench": [
                {"nick": player.nick, "score": round(score, 1)}
                for score, player in bench_scores
            ],
            "protect": protect_meta,
        },
        bool(protect_lines),
    )


def _best_staff(save: SaveGame, bit: int):
    candidates = [person for person in save.get_staff(team_only=True) if person.staff_type & bit]
    candidates.sort(key=lambda person: person.overall, reverse=True)
    return candidates[0] if candidates else None


def _staff_note(save: SaveGame) -> tuple[str, dict[str, Any], bool]:
    coach = _best_staff(save, COACH_BIT)
    analyst = _best_staff(save, ANALYST_BIT)
    coach_ok = bool(coach and coach.overall >= STAFF_READY_THRESHOLD)
    analyst_ok = bool(analyst and analyst.overall >= STAFF_READY_THRESHOLD)

    parts: list[str] = []
    for label, person, ok in (
        ("тренер", coach, coach_ok),
        ("аналитик", analyst, analyst_ok),
    ):
        if person:
            parts.append(
                f"{label}: {person.display_name} OVR {person.overall:.0f} "
                f"({staff_role_name(person.staff_type)})"
            )
        else:
            parts.append(f"{label}: нет")

    if coach_ok and analyst_ok:
        action = "Штат готов к ивенту."
    else:
        missing = []
        if not coach_ok:
            missing.append("тренера")
        if not analyst_ok:
            missing.append("аналитика")
        action = (
            f"Нанять/улучшить {', '.join(missing)} до OVR {STAFF_READY_THRESHOLD:.0f}+ "
            "перед важным матчем."
        )

    return (
        "Штат: " + "; ".join(parts) + ". " + action,
        {
            "coach": None
            if coach is None
            else {"name": coach.display_name, "overall": coach.overall, "ok": coach_ok},
            "analyst": None
            if analyst is None
            else {"name": analyst.display_name, "overall": analyst.overall, "ok": analyst_ok},
            "staff_ok": coach_ok and analyst_ok,
        },
        not (coach_ok and analyst_ok),
    )


def _our_active_offers(save: SaveGame) -> list[TransferOffer]:
    tag = save.team_tag
    return [
        offer
        for offer in save.get_transfer_offers()
        if offer.is_active and (offer.buyer_team == tag or offer.seller_team == tag)
    ]


def _transfer_note(save: SaveGame) -> tuple[str, dict[str, Any], bool]:
    roster = save.get_roster()
    starters = {player.nick for player in save.get_starters()}
    weakest = min(
        ((score_player(player, roster)[0], player) for player in save.get_starters()),
        key=lambda item: item[0],
        default=None,
    )
    offers = _our_active_offers(save)
    if not offers:
        return (
            "Трансферы: активных офферов нет — до ивента не ломайте основу без явного апгрейда.",
            {"active": 0, "urgent": []},
            False,
        )

    urgent: list[str] = []
    lines: list[str] = []
    for offer in offers[:5]:
        player = save.get_player_by_nick(offer.player_nick)
        direction = "покупка" if offer.buyer_team == save.team_tag else "продажа"
        if direction == "продажа" and offer.player_nick in starters:
            urgent.append(offer.player_nick)
            lines.append(
                f"не продавать стартера {offer.player_nick} до ивента без готовой замены"
            )
            continue
        if direction == "покупка" and player and weakest:
            gain = score_player(player, roster, target_role=player.role)[0]
            weak_score, weak_player = weakest
            if gain > weak_score + 5:
                urgent.append(player.nick)
                lines.append(
                    f"закрыть срочно покупку {player.nick}: score {gain:.1f} "
                    f"против {weak_player.nick} {weak_score:.1f}"
                )
            else:
                lines.append(f"покупку {player.nick} лучше не форсить перед ивентом")
            continue
        lines.append(f"{direction} {offer.player_nick}: не менять ядро в последний момент")

    return (
        f"Трансферы: активных офферов {len(offers)} — " + "; ".join(lines) + ".",
        {"active": len(offers), "urgent": urgent},
        bool(urgent),
    )


def build_tournament_prep(save: SaveGame) -> dict[str, Any]:
    map_note, map_meta = _map_pool_note(save)
    lineup_note, lineup_meta, lineup_risk = _lineup_note(save)
    staff_note, staff_meta, staff_risk = _staff_note(save)
    transfer_note, transfer_meta, transfer_risk = _transfer_note(save)
    risk = lineup_risk or staff_risk or transfer_risk
    return {
        "detail": " ".join([map_note, lineup_note, staff_note, transfer_note]),
        "priority": "high" if risk else "medium",
        "maps": map_meta["maps"],
        "pick": map_meta["pick"],
        "veto": map_meta["veto"],
        "lineup": lineup_meta,
        "staff": staff_meta,
        "staff_ok": bool(staff_meta.get("staff_ok")),
        "transfers": transfer_meta,
        "risk": risk,
    }


def analyze_tournament_prep(save: SaveGame) -> list[Recommendation]:
    prep = build_tournament_prep(save)
    if prep["pick"]:
        pick = ", ".join(prep["pick"])
        veto = ", ".join(prep["veto"]) if prep["veto"] else "нет уверенного бана"
        title = f"Турнир: пик {pick}, бан {veto}"
    else:
        title = "Турнир: готовность без статистики карт"

    return [
        Recommendation(
            priority=prep["priority"],
            category="tournament",
            title=title,
            detail=prep["detail"],
            meta={
                "kind": "tournament_prep",
                "maps": prep["maps"],
                "lineup": prep["lineup"],
                "staff_ok": prep["staff_ok"],
                "pick": prep["pick"],
                "veto": prep["veto"],
                "transfers": prep["transfers"],
            },
        )
    ]
