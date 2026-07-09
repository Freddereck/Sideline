from __future__ import annotations

from ..models import Recommendation
from ..save_loader import SaveGame
from .person_eval import format_hire_shortlist, recommend_staff_hire


def analyze_budget(save: SaveGame) -> list[Recommendation]:
    snap = save.get_budget_snapshot()
    staff = save.get_staff(team_only=True)
    roster = save.get_roster()
    recs: list[Recommendation] = []

    month_net = snap.month_income - snap.month_expense
    recs.append(
        Recommendation(
            priority="low",
            category="budget",
            title=f"Баланс: {snap.cash:,}",
            detail=(
                f"Касса {snap.cash:,} · месяц {month_net:+,} · ФОТ ~{snap.monthly_salaries:,}/мес."
            ),
            meta={"kind": "summary", "cash": snap.cash},
        )
    )

    # Finance staff: CFO only. CEO bit is the player-manager, not a hire.
    has_cfo = any(s.staff_type & 64 for s in staff)
    cfos = [s for s in staff if s.staff_type & 64]
    soft_reserve = snap.monthly_salaries * 3
    max_cfo_pay = (
        max(4000, int(snap.monthly_salaries * 0.35)) if snap.monthly_salaries else 8000
    )
    if not has_cfo:
        picks = recommend_staff_hire(
            save, 64, min_ovr=75, max_salary=max_cfo_pay, limit=3
        )
        if not picks:
            picks = recommend_staff_hire(save, 64, min_ovr=70, limit=3)
        recs.append(
            Recommendation(
                priority="high",
                category="budget",
                title="Действие: нанять CFO",
                detail=(
                    f"CEO = вы — не менять. Цель: OVR ≥70, ЗП ≤~{max_cfo_pay:,}. "
                    f"Кого брать: {format_hire_shortlist(picks, staff_type=64)}."
                ),
                meta={"kind": "hire_cfo", "names": [p.display_name for p in picks]},
            )
        )
    else:
        best = max(cfos, key=lambda s: s.overall)
        keep = best.overall >= 70
        if keep:
            recs.append(
                Recommendation(
                    priority="low",
                    category="budget",
                    title=f"CFO ок: {best.display_name}",
                    detail=f"OVR {best.overall:.0f}, ЗП {best.salary:,}. Держать.",
                )
            )
        else:
            locked = bool(getattr(best, "transfer_locked", False))
            unlock = getattr(best, "transfer_unlock", None)
            unlock_s = unlock.strftime("%d.%m.%Y") if unlock else "?"
            picks = recommend_staff_hire(
                save, 64, min_ovr=max(75.0, best.overall + 15), max_salary=max_cfo_pay, limit=3
            )
            if locked:
                recs.append(
                    Recommendation(
                        priority="medium",
                        category="budget",
                        title=f"CFO слаб: {best.display_name} (лок до {unlock_s})",
                        detail=(
                            f"OVR {best.overall:.0f} — ниже цели (≥70), но уволить нельзя до {unlock_s}. "
                            f"Не поднимайте ЗП. К разлоку: {format_hire_shortlist(picks, staff_type=64)}."
                        ),
                        meta={"kind": "cfo_locked", "current": best.display_name},
                    )
                )
            else:
                recs.append(
                    Recommendation(
                        priority="high",
                        category="budget",
                        title=f"Действие: заменить CFO {best.display_name}",
                        detail=(
                            f"Сейчас OVR {best.overall:.0f} — слабо (цель ≥70). "
                            f"Откажитесь / не продлевайте. Вместо: "
                            f"{format_hire_shortlist(picks, staff_type=64)}."
                        ),
                        meta={"kind": "replace_cfo", "current": best.display_name},
                    )
                )

    runway = None
    if snap.monthly_salaries > 0:
        runway = snap.cash / max(snap.monthly_salaries, 1)
        recs.append(
            Recommendation(
                priority="high" if runway < 6 else "medium" if runway < 12 else "low",
                category="budget",
                title=f"Запас по ФОТ: ~{runway:.1f} мес.",
                detail=(
                    f"При ФОТ {snap.monthly_salaries:,} касса {snap.cash:,} "
                    f"{'тесная' if runway < 6 else 'норма' if runway < 12 else 'комфорт'}."
                ),
            )
        )

    below_safe = snap.cash < soft_reserve
    spend = save.transfer_spend_budget()
    if below_safe:
        recs.append(
            Recommendation(
                priority="high",
                category="budget",
                title="Мало свободных денег на покупки",
                detail=(
                    f"Касса {snap.cash:,} < резерв 3×ФОТ ({soft_reserve:,}). "
                    f"На трансферы свободно ~{spend['available']:,}. "
                    "Сначала спонсор/продажа запасного — потом покупки."
                ),
            )
        )
    else:
        recs.append(
            Recommendation(
                priority="medium" if spend["mode"] == "careful" else "low",
                category="budget",
                title=f"На покупки свободно ~{spend['available']:,}",
                detail=f"Режим {spend['mode']}, резерв ФОТ {spend['reserve']:,}.",
                meta={"kind": "transfer_budget", **spend},
            )
        )

    # Psychologist for morale
    has_psych = any(s.staff_type & 8 for s in staff)
    weak_morale = [
        p for p in roster if p.status <= 3 or p.physical_status in (0, 1)
    ]
    if weak_morale:
        names = ", ".join(p.nick for p in weak_morale[:4])
        countries: list[str] = []
        for p in weak_morale:
            if p.country and p.country not in countries:
                countries.append(p.country)
        prefer = countries[:3]
        if not has_psych:
            picks = recommend_staff_hire(
                save,
                8,
                min_ovr=70,
                prefer_countries=prefer,
                limit=3,
            )
            if not picks:
                picks = recommend_staff_hire(save, 8, min_ovr=65, limit=3)
            nation_bit = (
                f"Лучше страна состава ({', '.join(prefer)}) или высокий скилл «психология»."
                if prefer
                else "Смотрите скилл «психология» и мотивацию."
            )
            recs.append(
                Recommendation(
                    priority="high",
                    category="budget",
                    title="Действие: нанять психолога",
                    detail=(
                        f"Мораль/статус: {names}. {nation_bit} "
                        f"Кого брать: {format_hire_shortlist(picks, staff_type=8)}."
                    ),
                    meta={
                        "kind": "hire_psych",
                        "names": [p.display_name for p in picks],
                    },
                )
            )
        else:
            psych = max((s for s in staff if s.staff_type & 8), key=lambda s: s.overall)
            recs.append(
                Recommendation(
                    priority="medium",
                    category="budget",
                    title=f"Мораль: психолог {psych.display_name} уже есть",
                    detail=(
                        f"Проблемные: {names}. Дайте отдых / игровое время; "
                        f"если OVR психолога <60 — ищите замену."
                    ),
                )
            )

    bench = save.get_bench()
    if bench and len(roster) > 6:
        top = sorted(bench, key=lambda p: p.salary, reverse=True)[0]
        recs.append(
            Recommendation(
                priority="medium",
                category="budget",
                title=f"Продать запас: {top.nick}",
                detail=f"ЗП {top.salary:,}/мес жрёт кассу без пользы в основе.",
            )
        )

    return recs
