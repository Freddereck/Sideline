from __future__ import annotations

from ..memory import media_rejection_count, recent_sponsor_rejections
from ..models import Recommendation, SponsorDeal, SponsorProfile
from ..save_loader import SaveGame


_REQ_LABELS = {
    8: "Активность / стрики",
    9: "Порог метрики",
    10: "Достижение / трофей",
    11: "Рейтинг / коэффициент",
    12: "Серия матчей",
    13: "Контент / соц. задача",
    16: "Медиа / подписки",
    17: "Медиа / охват",
    18: "Медиа / вовлечение",
    19: "Срок / дни",
    20: "Срок / дедлайн",
    21: "KPI с порогом",
    22: "KPI с коэффициентом",
    23: "KPI результата",
    24: "Пакет условий",
    25: "Составное условие",
}


def _fmt_value(value: int | float | str) -> str:
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


def _collect_key_values(value, out: list[int | float | str]) -> None:
    if len(out) >= 5:
        return
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float, str)):
        out.append(value)
        return
    if isinstance(value, list):
        for item in value:
            _collect_key_values(item, out)
            if len(out) >= 5:
                return


def sponsor_req_label(deal: SponsorDeal) -> str:
    """Человекочитаемый ярлык требования спонсора; названия пока эвристические."""
    label = _REQ_LABELS.get(deal.req_type, f"Требование #{deal.req_type}")
    values: list[int | float | str] = []
    if len(deal.raw_req) > 1:
        _collect_key_values(deal.raw_req[1], values)
    if values and values[0] == 0 and len(values) > 1:
        values = values[1:]
    if values:
        compact = " / ".join(_fmt_value(v) for v in values[:4])
        return f"{label} (эвристика; цель {compact})"
    return f"{label} (эвристика)"


def _reward_label(deal: SponsorDeal) -> str:
    if deal.reward_cash > 0:
        return f"cash {deal.reward_cash:,}"
    if deal.reward_item:
        return f"предмет {deal.reward_item}"
    return "награда неизвестна"


def _requirements_text(
    sponsor: SponsorProfile,
    *,
    inactive_only: bool = False,
    limit: int = 3,
) -> str:
    deals = [
        d
        for d in sponsor.deals
        if (d.reward_cash > 0 or d.reward_item) and (not inactive_only or not d.active)
    ]
    if not deals:
        return ""
    deals.sort(key=lambda d: (d.active, -(d.reward_cash or 0), d.req_type))
    parts = [f"{sponsor_req_label(d)} → {_reward_label(d)}" for d in deals[:limit]]
    if len(deals) > limit:
        parts.append(f"ещё {len(deals) - limit}")
    return "; ".join(parts)


def analyze_sponsors(save: SaveGame) -> list[Recommendation]:
    try:
        from ..memory import ingest_sponsor_rejections_from_save

        ingest_sponsor_rejections_from_save(save)
    except Exception:
        pass

    ours = save.get_sponsors(ours_only=True)
    all_sponsors = save.get_sponsors()
    recs: list[Recommendation] = []

    if not ours and not all_sponsors:
        return [
            Recommendation(
                priority="medium",
                category="sponsor",
                title="Спонсоры не найдены",
                detail="В сейве нет каталога спонсоров (SlotData[16]).",
            )
        ]

    active_total = sum(s.active_cash for s in ours)
    pot_total = sum(s.potential_cash for s in ours)
    types = sorted({s.type_name for s in ours})
    tiers = sorted({s.tier for s in ours})
    power = save.team_power()
    # Realistic tier band for this club
    if power < 45:
        aim, stretch = "D–C", "B"
    elif power < 65:
        aim, stretch = "C–B", "A"
    elif power < 80:
        aim, stretch = "B–A", "S"
    else:
        aim, stretch = "A–S", "S"
    # Media rejections pull realistic aim down until PR/reach improves
    media_n = media_rejection_count()
    if media_n >= 2 and aim in ("B–A", "A–S"):
        aim, stretch = "C–B", "B"
    recs.append(
        Recommendation(
            priority="high",
            category="sponsor",
            title=f"Портфель: {len(ours)} · тиры {', '.join(tiers) or '—'}",
            detail=(
                f"Выплаты ~{active_total:,}, потенциал ~{pot_total:,}. "
                f"Сила ~{power:.0f} → берите {aim}, тянитесь к {stretch} при шансе ≥40%. "
                "Тиры: D < C < B < A < S · обычно 1 спонсор на категорию."
            ),
            meta={"kind": "summary", "count": len(ours), "aim_tier": aim},
        )
    )

    # Media gate for Tier B+
    media_n = media_rejection_count()
    if media_n >= 1:
        from .person_eval import format_hire_shortlist, recommend_staff_hire

        staff = save.get_staff(team_only=True)
        has_pr = any(s.staff_type & 32 for s in staff)
        recent = recent_sponsor_rejections(5)
        names = ", ".join(
            r.get("sponsor") or "?"
            for r in recent
            if r.get("reason_code") == "media"
        )[:80]
        if not has_pr:
            picks = recommend_staff_hire(save, 32, min_ovr=70, limit=2)
            how = f"Нет PR-менеджера → наймите: {format_hire_shortlist(picks, staff_type=32, limit=2)}."
        else:
            how = "PR есть: закрывайте медиа-KPI текущих сделок и копите результаты/охват."
        recs.append(
            Recommendation(
                priority="high",
                category="sponsor",
                title=f"Блокер Tier B+: медиа ({media_n} отказ)",
                detail=(
                    f"Отказы по охвату/PR"
                    + (f": {names}" if names else "")
                    + f". {how} Пока цельтесь в {aim}; B+ — после роста медиа."
                ),
                meta={"kind": "media_gate", "count": media_n},
            )
        )

    # Current sponsors detail
    for sp in sorted(ours, key=lambda s: (s.active_cash, s.max_cash), reverse=True):
        chance = save.estimate_sponsor_accept_chance(sp)
        reqs = _requirements_text(sp, inactive_only=True) or _requirements_text(sp, limit=2)
        status = (
            f"активно ~{sp.active_cash:,}"
            if sp.active_cash
            else "контракт есть, cash 0 — проверьте условия"
        )
        recs.append(
            Recommendation(
                priority="medium" if sp.active_cash else "high",
                category="sponsor",
                title=f"Сейчас: {sp.name} · Tier {sp.tier} · {sp.type_name}",
                detail=(
                    f"{status}. Макс пакет {sp.max_cash:,} ({sp.tier_hint}). "
                    f"Шанс условий ~{chance}%. "
                    f"{'Сделать: ' + reqs + '.' if reqs else ''}"
                ),
                meta={
                    "kind": "current",
                    "sid": sp.sid,
                    "name": sp.name,
                    "tier": sp.tier,
                    "type": sp.type_name,
                    "chance": chance,
                },
            )
        )

    # Upgrades per category we already have
    our_by_type: dict[int, SponsorProfile] = {}
    for sp in ours:
        cur = our_by_type.get(sp.sponsor_type)
        if cur is None or sp.active_cash + sp.max_cash > cur.active_cash + cur.max_cash:
            our_by_type[sp.sponsor_type] = sp

    upgrades: list[tuple[int, SponsorProfile, SponsorProfile]] = []
    now = save.current_date
    for cand in all_sponsors:
        if cand.is_ours:
            continue
        if not cand.is_available(now):
            continue
        cur = our_by_type.get(cand.sponsor_type)
        if not cur:
            continue
        # Better if higher prestige or clearly higher cash potential
        better = (
            cand.prestige > cur.prestige
            or cand.max_cash >= cur.max_cash * 1.4
            or cand.potential_cash >= cur.potential_cash * 1.5
        )
        if not better:
            continue
        delta = cand.max_cash - cur.max_cash
        upgrades.append((delta, cand, cur))

    upgrades.sort(key=lambda x: (x[1].prestige, x[0]), reverse=True)
    shown = 0
    for delta, cand, cur in upgrades:
        chance = save.estimate_sponsor_accept_chance(cand)
        reqs = _requirements_text(cand, limit=2)
        # Prefer realistic upgrades; still show 1 stretch goal per category max later
        if chance < 22 and cand.prestige >= cur.prestige + 3:
            continue
        # Media gate: don't push Tier B+ as "take now" while PR rejections pile up
        if media_n >= 2 and cand.prestige >= 2 and chance < 45:
            continue
        recs.append(
            Recommendation(
                priority="high" if chance >= 40 and delta > 0 else "medium",
                category="sponsor",
                title=f"Взять: {cand.name} (Tier {cand.tier}) вместо {cur.name} (~{chance}%)",
                detail=(
                    f"{cand.type_name}: {cur.tier}→{cand.tier}, пакет {cur.max_cash:,}→{cand.max_cash:,}. "
                    f"{'Свободен.' if not cand.teams else 'Уже у: ' + ', '.join(cand.teams[:2]) + '.'} "
                    f"{'Условия: ' + reqs + '.' if reqs else ''}"
                ),
                meta={
                    "kind": "upgrade",
                    "from": cur.name,
                    "to": cand.name,
                    "tier": cand.tier,
                    "chance": chance,
                    "type": cand.type_name,
                },
            )
        )
        shown += 1
        if shown >= 6:
            break

    # If nothing realistic, show best stretch (highest chance among upgrades)
    if shown == 0 and upgrades:
        scored = [
            (save.estimate_sponsor_accept_chance(c), d, c, cur)
            for d, c, cur in upgrades
        ]
        scored.sort(reverse=True)
        for chance, delta, cand, cur in scored[:3]:
            reqs = _requirements_text(cand, limit=2)
            recs.append(
                Recommendation(
                    priority="low",
                    category="sponsor",
                    title=f"Позже: Tier {cand.tier} {cand.name} (~{chance}%)",
                    detail=(
                        f"Вместо {cur.name}: пакет {cand.max_cash:,}. Пока рано — копите силу/PR."
                    ),
                    meta={"kind": "stretch", "chance": chance, "to": cand.name, "tier": cand.tier},
                )
            )

    # Fill empty categories (we don't have) — skip locked/unavailable
    owned_types = set(our_by_type)
    fills: list[tuple[int, SponsorProfile]] = []
    now = save.current_date
    for cand in all_sponsors:
        if cand.is_ours or cand.sponsor_type in owned_types:
            continue
        if not cand.is_available(now):
            continue
        if cand.prestige >= 4 and save.team_power() < 60:
            continue  # too elite for now
        fills.append((cand.max_cash, cand))
    fills.sort(key=lambda x: (x[1].prestige <= 2, x[0]), reverse=True)
    seen_types: set[int] = set()
    for _, cand in fills:
        if cand.sponsor_type in seen_types:
            continue
        seen_types.add(cand.sponsor_type)
        chance = save.estimate_sponsor_accept_chance(cand)
        if chance < 20:
            continue
        reqs = _requirements_text(cand, limit=2)
        recs.append(
            Recommendation(
                priority="medium" if chance >= 35 else "low",
                category="sponsor",
                title=f"Предложить: {cand.name} · Tier {cand.tier} · {cand.type_name} (~{chance}%)",
                detail=(
                    f"Категории ещё нет. Пакет ~{cand.max_cash:,} ({cand.tier_hint}). "
                    f"{'Свободен.' if not cand.teams else 'Конкуренты: ' + ', '.join(cand.teams[:2]) + '.'} "
                    f"{'Условия: ' + reqs + '.' if reqs else ''}"
                ),
                meta={
                    "kind": "new",
                    "name": cand.name,
                    "tier": cand.tier,
                    "chance": chance,
                    "type": cand.type_name,
                },
            )
        )
        if len(seen_types) >= 4:
            break

    # Locked sponsors worth watching (don't propose)
    locked_bits = []
    for cand in all_sponsors:
        if cand.is_ours or cand.is_available(now):
            continue
        if cand.prestige < 2:
            continue
        if cand.sponsor_type in owned_types and cand.prestige <= our_by_type.get(
            cand.sponsor_type, cand
        ).prestige:
            continue
        until = cand.available_from.strftime("%d.%m.%Y") if cand.available_from else "?"
        locked_bits.append(f"{cand.name} (Tier {cand.tier}, {cand.type_name}) с {until}")
        if len(locked_bits) >= 3:
            break
    if locked_bits:
        recs.append(
            Recommendation(
                priority="low",
                category="sponsor",
                title="Пока недоступны (красный лок)",
                detail="; ".join(locked_bits) + " — не предлагать до даты.",
                meta={"kind": "locked"},
            )
        )

    if len(recs) <= 1:
        recs.append(
            Recommendation(
                priority="low",
                category="sponsor",
                title="Апгрейдов не видно",
                detail="Поднимите силу/PR команды — откроются более жирные пакеты.",
            )
        )
    return recs
