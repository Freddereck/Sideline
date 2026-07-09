from __future__ import annotations

from statistics import mean
from typing import Any

from ..models import Recommendation
from ..save_loader import MAP_NAMES, SaveGame


def _avg(values: list[float]) -> float:
    return mean(values) if values else 0.0


def map_pool_rows(save: SaveGame) -> list[dict[str, Any]]:
    """Team map pool from real MapStats only.

    PlayerProfile.map_skills are PlayerAttributes, not map ratings, so this
    analyzer deliberately uses team ADR and match results instead.
    """
    per_map = save.get_team_map_performance()
    result_totals: dict[int, dict[str, int]] = {}
    for result in save.iter_map_results():
        if result.map_index < 0:
            continue
        bucket = result_totals.setdefault(result.map_index, {"maps": 0, "wins": 0})
        bucket["maps"] += 1
        if result.won:
            bucket["wins"] += 1

    rows: list[dict[str, Any]] = []
    for map_index, adrs in per_map.items():
        if not adrs:
            continue
        totals = result_totals.get(map_index, {})
        maps = int(totals.get("maps") or len(adrs))
        wins = int(totals.get("wins") or 0)
        winrate = wins / maps if maps else 0.0
        avg_adr = _avg([float(v) for v in adrs])
        rows.append(
            {
                "map_index": map_index,
                "name": MAP_NAMES.get(map_index, f"Карта #{map_index}"),
                "maps": maps,
                "avg_adr": round(avg_adr, 1),
                "winrate": round(winrate, 3),
                "wins": wins,
            }
        )

    rows.sort(
        key=lambda row: (row["avg_adr"], row["winrate"], row["maps"]),
        reverse=True,
    )
    return rows


def map_pool_pick_veto(save: SaveGame) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    rows = map_pool_rows(save)
    pick_count = 2 if len(rows) >= 4 else 1
    veto_count = 2 if len(rows) >= 4 else 1
    best = rows[:pick_count]
    worst = sorted(
        rows,
        key=lambda row: (row["avg_adr"], row["winrate"], -row["maps"]),
    )[:veto_count]
    if len(rows) <= 1:
        worst = []
    return rows, best, worst


def _map_line(row: dict[str, Any]) -> str:
    return (
        f"{row['name']} — ADR {row['avg_adr']:.1f}, "
        f"WR {row['winrate'] * 100:.0f}%, {row['maps']} карт"
    )


def _names(rows: list[dict[str, Any]]) -> str:
    return ", ".join(str(row["name"]) for row in rows) if rows else "нет"


def analyze_map_pool(save: SaveGame) -> list[Recommendation]:
    rows, best, worst = map_pool_pick_veto(save)
    if not rows:
        return [
            Recommendation(
                priority="low",
                category="tactics",
                title="Map pool: нет статистики карт",
                detail=(
                    "В MapStats нет сыгранных карт вашей команды. Сыграйте 2-3 карты — "
                    "после этого появятся подсказки по пикам, банам и тренировкам."
                ),
                meta={"kind": "map_pool", "maps": [], "pick": [], "veto": []},
            )
        ]

    top_text = "; ".join(_map_line(row) for row in best)
    weak_text = "; ".join(_map_line(row) for row in worst) if worst else "данных для уверенного вето мало"
    pick_names = _names(best)
    veto_names = _names(worst)
    title = f"Map pool: пик {pick_names}"
    if worst:
        title += f" / вето {veto_names}"

    return [
        Recommendation(
            priority="medium",
            category="tactics",
            title=title,
            detail=(
                f"По командному ADR лучшие карты: {top_text}. "
                f"Слабые карты: {weak_text}. "
                f"В bo1/bo3 просите пик {pick_names}; баньте {veto_names}, "
                "пока тренировки и свежие матчи не поднимут ADR."
            ),
            meta={
                "kind": "map_pool",
                "maps": rows,
                "pick": [row["name"] for row in best],
                "veto": [row["name"] for row in worst],
            },
        )
    ]
