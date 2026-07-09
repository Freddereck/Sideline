from __future__ import annotations

from ..models import Recommendation
from ..save_loader import SaveGame
from ..staff_types import staff_role_name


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
                f"Как в «Финансы»: общий баланс {snap.cash:,} "
                f"(старт {snap.starting_capital:,} + доходы {snap.total_income:,} "
                f"− расходы {snap.total_expense:,}). "
                f"Этот месяц: +{snap.month_income:,} / −{snap.month_expense:,} "
                f"(нетто {month_net:+,}). "
                f"ФОТ сейчас ~{snap.monthly_salaries:,}/мес (игроки+штат)."
            ),
            meta={"kind": "summary", "cash": snap.cash},
        )
    )

    recs.append(
        Recommendation(
            priority="low",
            category="budget",
            title="Накопленные расходы по категориям",
            detail=(
                f"Зарплаты {snap.expense_salaries:,}, "
                f"маркетинг {snap.expense_marketing:,}, "
                f"операционка {snap.expense_operating:,}, "
                f"трансферы {snap.expense_transfers:,}"
                + (f", прочее {snap.expense_other:,}" if snap.expense_other else "")
                + ". Это не «касса» — это разбивка трат за карьеру (как pie на экране Финансы)."
            ),
            meta={
                "kind": "expense_breakdown",
                "salaries": snap.expense_salaries,
                "marketing": snap.expense_marketing,
                "operating": snap.expense_operating,
                "transfers": snap.expense_transfers,
            },
        )
    )

    # Finance staff: CFO only. CEO bit is the player-manager, not a hire.
    has_cfo = any(s.staff_type & 64 for s in staff)
    cfos = [s for s in staff if s.staff_type & 64]
    if not has_cfo:
        recs.append(
            Recommendation(
                priority="high",
                category="budget",
                title="Нужен финансовый директор (CFO)",
                detail=(
                    f"CEO — это вы ({save.manager_name or 'менеджер'}), его не заменяют. "
                    "Наймите CFO — иначе бюджетные алерты и ФОТ хуже контролируются."
                ),
            )
        )
    else:
        best = max(cfos, key=lambda s: s.overall)
        keep = best.overall >= 55
        recs.append(
            Recommendation(
                priority="medium" if keep else "high",
                category="budget",
                title=f"CFO: {best.display_name}",
                detail=(
                    f"Overall {best.overall:.0f}, зарплата {best.salary:,}. "
                    f"{'Держать.' if keep else 'Слабый CFO — ищите замену финансового директора.'} "
                    f"CEO = вы ({save.manager_name or '?'}), не трогать."
                ),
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
                    f"При ФОТ {snap.monthly_salaries:,} баланс {snap.cash:,} "
                    f"{'тесный — режьте ЗП/продавайте лишнее' if runway < 6 else 'нормальный' if runway < 12 else 'комфортный'}."
                ),
            )
        )

    soft_reserve = snap.monthly_salaries * 3
    below_safe = snap.cash < soft_reserve
    spend = save.transfer_spend_budget()
    if below_safe:
        recs.append(
            Recommendation(
                priority="high",
                category="budget",
                title="Баланс ниже мягкого резерва (3× ФОТ)",
                detail=(
                    f"{snap.cash:,} < {soft_reserve:,}. "
                    f"На трансферы свободно ~{spend['available']:,} (режим {spend['mode']}). "
                    "Приоритет: спонсоры, призовые, продажа скамейки; "
                    "не берите дорогих трансферов без окупаемости."
                ),
            )
        )
    else:
        recs.append(
            Recommendation(
                priority="medium" if spend["mode"] == "careful" else "low",
                category="budget",
                title=f"Трансферный бюджет: {spend['available']:,}",
                detail=(
                    f"Режим {spend['mode']}: касса {spend['cash']:,}, "
                    f"резерв ФОТ {spend['reserve']:,}, runway ~{spend['runway_months']} мес. "
                    "Скаутинг режет цели по этому лимиту."
                ),
                meta={"kind": "transfer_budget", **spend},
            )
        )

    avg_skill = sum(p.skill for p in roster) / len(roster) if roster else 0
    bench = save.get_bench()
    weak_morale = [p for p in roster if p.morale < 30 or p.status in (3, 4)]
    spend_pool = max(0, snap.cash - soft_reserve - snap.monthly_salaries)

    if below_safe or (runway is not None and runway < 6):
        recs.append(
            Recommendation(
                priority="high",
                category="budget",
                title="Куда вкладывать сейчас: выживание",
                detail=(
                    "1) Зарплаты и продления ключевых. 2) Психолог/физио при низкой морали. "
                    "3) Не покупайте звёзд. 4) Продайте лишний запас за кэш."
                ),
            )
        )
    elif avg_skill < 50:
        recs.append(
            Recommendation(
                priority="high",
                category="budget",
                title="Куда вкладывать: усиление основы",
                detail=(
                    f"Свободный пул ~{spend_pool:,}. "
                    "Приоритет — 1 замена слабого стартера (Teamwork+skill), затем тренер/аналитик. "
                    "Турнирные взносы — только если основа стабильна."
                ),
            )
        )
    else:
        recs.append(
            Recommendation(
                priority="medium",
                category="budget",
                title="Куда вкладывать: развитие",
                detail=(
                    f"Пул ~{spend_pool:,}. "
                    "Инфра: хед-коуч/аналитик, скаут, сплочённость состава, "
                    "точечный апгрейд роли. Держите резерв ≥ 3× ФОТ."
                ),
            )
        )

    if weak_morale:
        names = ", ".join(p.nick for p in weak_morale[:4])
        recs.append(
            Recommendation(
                priority="high",
                category="budget",
                title="Бюджет на мораль/статус",
                detail=f"Проблемные: {names}. Вложитесь в психолога/отдых раньше трансферов.",
            )
        )

    if bench and len(roster) > 6:
        expensive_bench = sorted(bench, key=lambda p: p.salary, reverse=True)
        top = expensive_bench[0]
        recs.append(
            Recommendation(
                priority="medium",
                category="budget",
                title=f"Запас ест бюджет: {top.nick}",
                detail=(
                    f"Зарплата {top.salary:,}. Если не ротируете в основу — продайте "
                    "или урежьте контракт."
                ),
            )
        )

    return recs
