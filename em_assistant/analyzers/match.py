from __future__ import annotations

from statistics import mean

from ..models import MapResult, Recommendation
from ..save_loader import MAP_NAMES, SaveGame, role_name
from .player_eval import explain_player_score, score_player


def _avg(values: list[float]) -> float:
    return mean(values) if values else 0.0


def analyze_last_loss(save: SaveGame) -> list[Recommendation]:
    maps = save.iter_map_results()
    losses = [m for m in maps if not m.won]
    # Prefer roster history when MapOverallRecord is incomplete / wrong map
    roster_maps = save.iter_recent_team_maps_from_roster(16)
    roster_losses = [m for m in roster_maps if not m.get("won")]
    if roster_losses:
        last_r = roster_losses[-1]
        # If MapStats last loss disagrees on map/date, trust denser roster history
        if not losses or (
            losses[-1].map_index != last_r["map_index"]
            or (
                losses[-1].date
                and abs((losses[-1].date - last_r["date"]).total_seconds()) > 86400
            )
        ):
            return _analyze_roster_map_loss(save, last_r)
    if not losses:
        if roster_losses:
            return _analyze_roster_map_loss(save, roster_losses[-1])
        return [
            Recommendation(
                priority="low",
                category="match",
                title="Нет недавних поражений",
                detail="В сохранении не найдено проигранных карт для вашей команды.",
            )
        ]
    return _analyze_map_loss(save, losses[-1])


def analyze_last_map(save: SaveGame) -> list[Recommendation]:
    maps = save.iter_map_results()
    roster_maps = save.iter_recent_team_maps_from_roster(12)
    if roster_maps and (
        not maps
        or (
            maps[-1].date
            and roster_maps[-1]["date"]
            and roster_maps[-1]["date"] > maps[-1].date
        )
        or (maps and maps[-1].map_index != roster_maps[-1]["map_index"])
    ):
        last_r = roster_maps[-1]
        if last_r.get("won"):
            return [
                Recommendation(
                    priority="low",
                    category="match",
                    title=f"Последняя карта: {last_r['map_name']} (победа)",
                    detail="По истории состава. Детали MapStats могут отставать.",
                    meta={"map": last_r["map_name"], "won": True},
                )
            ]
        return _analyze_roster_map_loss(save, last_r)
    if not maps:
        return [
            Recommendation(
                priority="low",
                category="match",
                title="Нет данных о матчах",
                detail="Файлы MapStats пусты или не содержат вашу команду.",
            )
        ]
    last = maps[-1]
    if last.won:
        return _analyze_map_win(save, last)
    return _analyze_map_loss(save, last)


def _analyze_roster_map_loss(save: SaveGame, row: dict) -> list[Recommendation]:
    map_name = row.get("map_name") or MAP_NAMES.get(row.get("map_index", -1), "?")
    date = row.get("date")
    date_str = date.strftime("%d.%m") if date else "?"
    return [
        Recommendation(
            priority="high",
            category="match",
            title=f"Тренировать {map_name}",
            detail=(
                f"Поражение ~{date_str} на {map_name} (история состава, {row.get('votes', 0)} записей). "
                f"Добавьте карту в недельный план и проверьте тактики CT/T."
            ),
            meta={
                "map": map_name,
                "map_index": row.get("map_index"),
                "source": "roster_history",
            },
        )
    ]


def _analyze_map_loss(save: SaveGame, match: MapResult) -> list[Recommendation]:
    recs: list[Recommendation] = []
    date_str = match.date.strftime("%d.%m.%Y") if match.date else "?"
    opp_power = save.team_power(match.opponent)
    our_power = save.team_power()
    header = (
        f"Поражение {date_str} на {match.map_name}: "
        f"{save.display_team} {match.rounds_won}-{match.rounds_lost} против {match.opponent}"
    )
    recs.append(
        Recommendation(
            priority="high",
            category="match",
            title=header,
            detail=(
                f"Сила основы: мы ~{our_power:.0f}, соперник ~{opp_power:.0f}. "
                "Ниже — слабые звенья, тренировки и влияние на состав."
            ),
        )
    )

    if not match.players:
        return recs

    avg_adr = _avg([p.adr for p in match.players])
    if len({p.rating for p in match.players}) <= 1:
        ranked = sorted(match.players, key=lambda p: (p.adr, p.kd, p.kills))
    else:
        ranked = sorted(match.players, key=lambda p: (p.rating, p.adr, p.kd))

    for player in ranked[:2]:
        profile = save.get_player_by_nick(player.nick)
        role = role_name(profile.role) if profile else "?"
        morale = profile.morale if profile else "?"
        status = profile.status_name if profile else "?"
        slot = ""
        if profile:
            slot = "основа" if profile.is_starter else ("запас" if profile.is_bench else "")
        recs.append(
            Recommendation(
                priority="high",
                category="match",
                title=f"Слабое звено: {player.nick}",
                detail=(
                    f"K/D {player.kills}/{player.deaths}, ADR {player.adr:.1f} "
                    f"(среднее {avg_adr:.1f}). Роль: {role}, {slot}, "
                    f"мораль: {morale}, статус: {status}. "
                    f"Замена в основе, тренировка на {match.map_name} или ротация с запаса."
                ),
            )
        )

    recs.extend(_post_match_plan(save, match, won=False, weak_nicks=[p.nick for p in ranked[:2]]))
    recs.extend(_training_after_map(save, match, won=False))
    return _dedupe(recs)


def _analyze_map_win(save: SaveGame, match: MapResult) -> list[Recommendation]:
    recs: list[Recommendation] = []
    date_str = match.date.strftime("%d.%m.%Y") if match.date else "?"
    recs.append(
        Recommendation(
            priority="low",
            category="match",
            title=f"Победа {date_str} на {match.map_name} против {match.opponent}",
            detail=(
                f"Счёт {match.rounds_won}-{match.rounds_lost}. "
                f"Сила: мы ~{save.team_power():.0f}, они ~{save.team_power(match.opponent):.0f}."
            ),
        )
    )

    weak_nicks: list[str] = []
    if match.players:
        mvp = max(match.players, key=lambda p: (p.adr, p.kd, p.kills))
        recs.append(
            Recommendation(
                priority="low",
                category="match",
                title=f"MVP карты: {mvp.nick}",
                detail=f"ADR {mvp.adr:.1f}, K/D {mvp.kills}/{mvp.deaths}. Держите в основе.",
            )
        )

        avg_adr = _avg([p.adr for p in match.players])
        for player in match.players:
            if player.adr < avg_adr * 0.8:
                weak_nicks.append(player.nick)
                profile = save.get_player_by_nick(player.nick)
                status = profile.status_name if profile else "?"
                recs.append(
                    Recommendation(
                        priority="medium",
                        category="match",
                        title=f"Даже в победе слаб: {player.nick}",
                        detail=(
                            f"ADR {player.adr:.1f} при среднем {avg_adr:.1f}, статус {status}. "
                            f"Тренировка на {match.map_name} / проверка морали."
                        ),
                    )
                )

    recs.extend(_post_match_plan(save, match, won=True, weak_nicks=weak_nicks))
    recs.extend(_training_after_map(save, match, won=True))
    return _dedupe(recs)


def _post_match_plan(
    save: SaveGame,
    match: MapResult,
    *,
    won: bool,
    weak_nicks: list[str],
) -> list[Recommendation]:
    recs: list[Recommendation] = []
    roster = save.get_roster()
    bench = save.get_bench()

    actions: list[str] = []
    if not won:
        actions.append("Не игнорируйте поражение: разберите демо/тактику CT и T.")
    for nick in weak_nicks:
        profile = save.get_player_by_nick(nick)
        if not profile:
            continue
        if profile.status in (1, 2, 5):
            actions.append(f"{nick}: статус {profile.status_name} — отдых/физио до следующего матча.")
        elif profile.morale < 35:
            actions.append(f"{nick}: мораль {profile.morale} — психолог / разговор / скамейка.")
        elif profile.is_starter and bench:
            better = [
                b for b in bench
                if score_player(b, roster)[0] > score_player(profile, roster)[0] + 2
            ]
            if better:
                actions.append(
                    f"Ротация: {better[0].nick} вместо {nick} в основе на ближайший матч."
                )
            else:
                actions.append(
                    f"{nick}: индивидуальная тренировка на {match.map_name} + роль {role_name(profile.role)}."
                )
        else:
            actions.append(f"{nick}: точечная тренировка на {match.map_name}.")

    # Impact on transfer/scout priorities
    if weak_nicks and not won:
        nick = weak_nicks[0]
        profile = save.get_player_by_nick(nick)
        if profile:
            actions.append(
                f"Скаутинг: ищите замену роли {role_name(profile.role)} с сильным Teamwork "
                f"(сейчас у {nick}: TW {profile.language_skill:.0f})."
            )

    if actions:
        recs.append(
            Recommendation(
                priority="high" if not won else "medium",
                category="match",
                title="План после матча",
                detail=" ".join(actions[:6]),
            )
        )
    return recs


def _training_after_map(
    save: SaveGame,
    match: MapResult,
    *,
    won: bool,
) -> list[Recommendation]:
    recs: list[Recommendation] = []
    team_maps = save.get_team_map_performance()

    if match.map_index >= 0:
        map_name = MAP_NAMES.get(match.map_index, match.map_name)
        if won:
            recs.append(
                Recommendation(
                    priority="medium",
                    category="tactics",
                    title=f"Закрепить {map_name}",
                    detail=(
                        f"Вы выиграли на {map_name}. Поставьте 1-2 тренировки на эту карту, "
                        "чтобы поднять уверенность состава."
                    ),
                )
            )
        else:
            recs.append(
                Recommendation(
                    priority="high",
                    category="tactics",
                    title=f"Тренировать {map_name}",
                    detail=(
                        f"Поражение на {map_name}. Добавьте карту в недельный план "
                        "и проверьте тактики CT/T. Слабым игрокам — индивидуальные слоты."
                    ),
                )
            )

    if team_maps:
        weakest_map = min(
            team_maps,
            key=lambda m: mean(team_maps[m]) if team_maps[m] else 999,
        )
        weakest_adr = mean(team_maps[weakest_map])
        if match.map_index != weakest_map:
            recs.append(
                Recommendation(
                    priority="medium",
                    category="tactics",
                    title=f"Слабое место по пулу: {MAP_NAMES.get(weakest_map, weakest_map)}",
                    detail=(
                        f"Средний ADR на карте {weakest_adr:.1f}. "
                        "Стоит добавить в тренировки, даже если последний матч был на другой карте."
                    ),
                )
            )

    return recs


def _dedupe(recs: list[Recommendation]) -> list[Recommendation]:
    seen: set[tuple[str, str]] = set()
    out: list[Recommendation] = []
    for rec in recs:
        key = (rec.title, rec.category)
        if key in seen:
            continue
        seen.add(key)
        out.append(rec)
    return out
