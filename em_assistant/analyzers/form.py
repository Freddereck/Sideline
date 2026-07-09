from __future__ import annotations

from statistics import median

from ..models import Recommendation
from ..save_loader import SaveGame


def analyze_form(save: SaveGame) -> list[Recommendation]:
    roster = save.get_roster()
    if not roster or not save.iter_map_results():
        return []

    forms = {
        p.nick: save.get_player_match_form(p.nick, last_n=6)
        for p in roster
    }
    forms = {nick: form for nick, form in forms.items() if form.get("n", 0) >= 2}
    if not forms:
        return []

    starters = [p for p in roster if p.is_starter] or roster[:5]
    bench = [p for p in roster if p.is_bench or p not in starters]
    starter_forms = [forms[p.nick] for p in starters if p.nick in forms]
    if not starter_forms:
        return []

    med_rating = median(float(f["avg_rating"]) for f in starter_forms)
    med_adr = median(float(f["avg_adr"]) for f in starter_forms)
    recs: list[Recommendation] = []

    falling_lines: list[str] = []
    critical = False
    falling_meta: list[dict] = []
    for player in starters:
        form = forms.get(player.nick)
        if not form or form.get("trend") != "down":
            continue
        avg_rating = float(form["avg_rating"])
        avg_adr = float(form["avg_adr"])
        below_core = avg_rating < med_rating - 0.05 or avg_adr < med_adr - 5
        critical = critical or below_core
        falling_lines.append(
            f"{player.nick}: {form['n']} карт, ADR {avg_adr:.1f}, rating {avg_rating:.2f} "
            f"(медиана основы {med_adr:.1f}/{med_rating:.2f})."
        )
        falling_meta.append(
            {
                "nick": player.nick,
                "avg_adr": avg_adr,
                "avg_rating": avg_rating,
                "n": form["n"],
                "below_core": below_core,
            }
        )

    if falling_lines:
        recs.append(
            Recommendation(
                priority="high" if critical else "medium",
                category="form",
                title="Форма основы падает",
                detail=(
                    "\n".join(falling_lines[:5])
                    + "\nДействие: снизьте нагрузку или проверьте замену на ближайшую карту."
                ),
                meta={"kind": "falling_form", "players": falling_meta},
            )
        )

    weak_lines: list[str] = []
    weak_meta: list[dict] = []
    for player in starters:
        form = forms.get(player.nick)
        if not form:
            continue
        avg_rating = float(form["avg_rating"])
        avg_adr = float(form["avg_adr"])
        if avg_rating <= med_rating - 0.10 or avg_adr <= med_adr - 8:
            weak_lines.append(
                f"{player.nick}: {form['n']} карт ниже основы — ADR {avg_adr:.1f}, "
                f"rating {avg_rating:.2f}; медиана {med_adr:.1f}/{med_rating:.2f}."
            )
            weak_meta.append(
                {
                    "nick": player.nick,
                    "avg_adr": avg_adr,
                    "avg_rating": avg_rating,
                    "n": form["n"],
                }
            )

    if weak_lines:
        recs.append(
            Recommendation(
                priority="high",
                category="form",
                title="Ротация по форме",
                detail="\n".join(weak_lines[:5]) + "\nДействие: сравните с запасом и дайте отдых.",
                meta={"kind": "rotation_watch", "players": weak_meta},
            )
        )

    bench_lines: list[str] = []
    bench_meta: list[dict] = []
    for player in bench:
        form = forms.get(player.nick)
        if not form:
            continue
        avg_rating = float(form["avg_rating"])
        avg_adr = float(form["avg_adr"])
        if form.get("trend") == "up" and (avg_rating >= med_rating + 0.05 or avg_adr >= med_adr + 5):
            bench_lines.append(
                f"{player.nick}: запас в плюсе — ADR {avg_adr:.1f}, rating {avg_rating:.2f} "
                f"за {form['n']} карт."
            )
            bench_meta.append(
                {
                    "nick": player.nick,
                    "avg_adr": avg_adr,
                    "avg_rating": avg_rating,
                    "n": form["n"],
                }
            )

    if bench_lines:
        recs.append(
            Recommendation(
                priority="medium",
                category="form",
                title="Запас просится в ротацию",
                detail="\n".join(bench_lines[:4]) + "\nДействие: тест в стартовом составе.",
                meta={"kind": "bench_form", "players": bench_meta},
            )
        )

    return recs
