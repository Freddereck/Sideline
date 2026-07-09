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
    # Prefer MapStats losses with player rows; roster history only as fallback
    if losses and losses[-1].players:
        return _analyze_map_loss(save, losses[-1])
    roster_maps = save.iter_recent_team_maps_from_roster(16)
    roster_losses = [m for m in roster_maps if not m.get("won")]
    if roster_losses:
        return _analyze_roster_map_loss(save, roster_losses[-1])
    if losses:
        return _analyze_map_loss(save, losses[-1])
    return [
        Recommendation(
            priority="low",
            category="match",
            title="Нет недавних поражений",
            detail="В сохранении не найдено проигранных карт для вашей команды.",
        )
    ]


def analyze_last_map(save: SaveGame) -> list[Recommendation]:
    maps = save.iter_map_results()
    roster_maps = save.iter_recent_team_maps_from_roster(12)

    # Prefer MapStats when it has real player rows — roster history is a fallback
    # and must not override a denser MapStats card just because map_index differs.
    if maps and maps[-1].players:
        last = maps[-1]
        # Same-day series (Bo3): summarize all maps that day vs same opponent
        series = _same_day_series(maps, last)
        if len(series) >= 2:
            return _analyze_series(save, series)
        if last.won:
            return _analyze_map_win(save, last)
        return _analyze_map_loss(save, last)

    if roster_maps and (
        not maps
        or (
            maps[-1].date
            and roster_maps[-1]["date"]
            and roster_maps[-1]["date"] > maps[-1].date
        )
    ):
        last_r = roster_maps[-1]
        if last_r.get("won"):
            return [
                Recommendation(
                    priority="medium",
                    category="match",
                    title=f"Последняя карта: {last_r['map_name']} (победа)",
                    detail=(
                        "По истории состава (MapStats без детальной статистики). "
                        "Закрепите карту в тренировках; полный разбор появится, когда "
                        "подтянется MapOverallRecord."
                    ),
                    meta={"map": last_r["map_name"], "won": True, "source": "roster_history"},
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


def _same_day_series(maps: list[MapResult], last: MapResult) -> list[MapResult]:
    if not last.date:
        return [last]
    day = last.date.date()
    opp = last.opponent
    series = [
        m
        for m in maps
        if m.date
        and m.date.date() == day
        and (not opp or m.opponent == opp)
    ]
    return series if series else [last]


def _analyze_series(save: SaveGame, series: list[MapResult]) -> list[Recommendation]:
    """Bo2/Bo3 same-day maps vs one opponent — full post-match card."""
    series = sorted(series, key=lambda m: (m.date or 0, m.map_name))
    last = series[-1]
    wins = sum(1 for m in series if m.won)
    losses = len(series) - wins
    date_str = last.date.strftime("%d.%m.%Y") if last.date else "?"
    opp = last.opponent or "?"
    map_bits = [
        f"{m.map_name} {m.rounds_won}-{m.rounds_lost} ({'W' if m.won else 'L'})"
        for m in series
    ]
    series_won = wins > losses
    recs: list[Recommendation] = [
        Recommendation(
            priority="medium" if series_won else "high",
            category="match",
            title=(
                f"{'Победа' if series_won else 'Поражение'} серии {date_str} "
                f"vs {opp}: {wins}:{losses}"
            ),
            detail=(
                f"Карты: {'; '.join(map_bits)}. "
                f"Сила: мы ~{save.team_power():.0f}, они ~{save.team_power(opp):.0f}."
            ),
            meta={
                "kind": "series",
                "opponent": opp,
                "wins": wins,
                "losses": losses,
                "maps": [m.map_name for m in series],
            },
        )
    ]

    # Aggregate player ADR across series maps
    by_nick: dict[str, list] = {}
    for m in series:
        for p in m.players or []:
            by_nick.setdefault(p.nick, []).append(p)
    if by_nick:
        ranked = sorted(
            by_nick.items(),
            key=lambda kv: (
                _avg([p.adr for p in kv[1]]),
                _avg([p.kd for p in kv[1]]),
            ),
            reverse=True,
        )
        mvp_nick, mvp_rows = ranked[0]
        mvp_adr = _avg([p.adr for p in mvp_rows])
        mvp_k = sum(p.kills for p in mvp_rows)
        mvp_d = sum(p.deaths for p in mvp_rows)
        recs.append(
            Recommendation(
                priority="low",
                category="match",
                title=f"MVP серии: {mvp_nick}",
                detail=f"Ср. ADR {mvp_adr:.0f}, суммарно {mvp_k}/{mvp_d} K/D по {len(mvp_rows)} картам.",
            )
        )
        weak_nicks = []
        avg_all = _avg([_avg([p.adr for p in rows]) for rows in by_nick.values()])
        for nick, rows in ranked:
            adr = _avg([p.adr for p in rows])
            if adr < avg_all * 0.8:
                weak_nicks.append(nick)
                recs.append(
                    Recommendation(
                        priority="medium",
                        category="match",
                        title=f"{'Даже в победе слаб' if series_won else 'Провал'}: {nick}",
                        detail=(
                            f"Ср. ADR {adr:.0f} при среднем {avg_all:.0f} по серии. "
                            f"Ротация / тренировка / проверка формы."
                        ),
                    )
                )
        # Use last map for training hooks + plan
        recs.extend(
            _post_match_plan(save, last, won=series_won, weak_nicks=weak_nicks[:2])
        )
        for m in series:
            recs.extend(_training_after_map(save, m, won=m.won))
    return _dedupe(recs)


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
        if profile.physical_status in (0, 1):
            actions.append(
                f"{nick}: {profile.physical_status_name} — отдых/физио до следующего матча."
            )
        elif profile.status <= 3:
            actions.append(
                f"{nick}: статус {profile.status_name} — психолог / разговор / скамейка."
            )
        elif profile.status == 4:
            actions.append(
                f"{nick}: {profile.status_name} после поражения — разговор/психолог по желанию."
            )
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
