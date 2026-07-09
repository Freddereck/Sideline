from __future__ import annotations

from ..models import PlayerProfile, Recommendation
from ..save_loader import SaveGame, role_name
from .person_eval import evaluate_player
from .player_eval import (
    A_AWP,
    A_CLUTCH,
    A_CREATIVITY,
    A_ENDURANCE,
    A_GRENADES,
    A_HEALTH,
    A_LEADER,
    A_RESILIENCE,
    A_RIFLE,
    A_SKILL,
    A_TEAMWORK,
    A_VISION,
    explain_player_score,
    pick_weakest_roster_player,
    score_player,
)

# In-game technical roles (scout filters). Primary[18]+secondary[19]+IGL flag[23].
# Ideal lineup coverage (soft): 1 AWPer, 1 IGL, mix of Support/Lurker/Entry/2nd Sniper.
LINEUP_TECH_NEEDS = (
    ("AWPer", 1),
    ("IGL", 1),
    ("Support", 1),
    ("Lurker", 1),
    ("Entry", 1),
)


def analyze_scouting(save: SaveGame) -> list[Recommendation]:
    roster = save.get_roster()
    recs: list[Recommendation] = []

    if not roster:
        return [
            Recommendation(
                priority="medium",
                category="scout",
                title="Состав не найден",
                detail="Невозможно определить, какие роли нужно усилить.",
            )
        ]

    starters = [p for p in roster if p.is_starter] or roster
    budget = save.transfer_spend_budget()
    recs.append(_budget_gate_rec(budget))

    replace_targets = _replacement_queue(save, roster, starters)
    missing_specs = _missing_tech_roles(starters)

    role_line = ", ".join(f"{p.nick}={p.role_label}" for p in starters)
    recs.append(
        Recommendation(
            priority="low",
            category="scout",
            title="Роли основы (как в игре)",
            detail=(
                f"{role_line}. "
                "В сейве: primary AWPer/Rifler + secondary Entry/Support/Lurker/2nd Sniper + флаг IGL."
            ),
            meta={"kind": "role_map", "lineup": [p.role_label for p in starters]},
        )
    )

    if missing_specs:
        recs.append(
            Recommendation(
                priority="high",
                category="scout",
                title=f"Нужны роли: {', '.join(missing_specs)}",
                detail=(
                    "Ищите в скаутинге по техническим ролям игры: "
                    "IGL, AWPer, Rifler, Support, Lurker, Entry, 2nd Sniper "
                    "(часто как Rifler+Support / Rifler+Lurker / Rifler+Entry / AWPer+Support). "
                    f"Сейчас в основе не закрыто: {', '.join(missing_specs)}. "
                    + (
                        "Entry = secondary Entry (Rifler+Entry), не отдельный primary."
                        if "Entry" in missing_specs
                        else ""
                    )
                ),
                meta={"kind": "specialty_gaps", "missing": missing_specs},
            )
        )

    if replace_targets:
        lines = []
        for p, verdict in replace_targets[:3]:
            lines.append(
                f"{p.nick} ({p.role_label}, {verdict.verdict}, оценка {verdict.score:.0f})"
            )
        recs.append(
            Recommendation(
                priority="high",
                category="scout",
                title=f"Кого меняем: {replace_targets[0][0].nick}",
                detail=(
                    "Очередь на выход из основы: "
                    + "; ".join(lines)
                    + ". Новые цели ниже привязаны к этим игрокам."
                ),
                meta={
                    "kind": "replace_queue",
                    "nicks": [p.nick for p, _ in replace_targets],
                },
            )
        )

    # Prefer bench rotation before buying
    weakest = replace_targets[0][0] if replace_targets else pick_weakest_roster_player(
        roster, starters_only=True
    )
    bench = save.get_bench()
    if bench and weakest:
        best_bench = max(bench, key=lambda p: score_player(p, roster)[0])
        if score_player(best_bench, roster)[0] > score_player(weakest, roster)[0] + 2:
            recs.append(
                Recommendation(
                    priority="high",
                    category="scout",
                    title=f"Сначала ротация: {best_bench.nick} с запаса",
                    detail=(
                        f"Запас уже сильнее {weakest.nick}. "
                        f"Прежде чем покупать — поставьте {best_bench.nick} в основу. "
                        f"{explain_player_score(best_bench, roster)}"
                    ),
                )
            )

    if budget["mode"] == "freeze":
        recs.append(
            Recommendation(
                priority="high",
                category="scout",
                title="Покупки заморожены — сначала финансы",
                detail=(
                    f"Баланс {budget['cash']:,}, ФОТ {budget['monthly_salaries']:,}/мес "
                    f"(~{budget['runway_months']} мес.). "
                    "Держите кэш на зарплаты; скаутинг — только шортлист без офферов."
                ),
            )
        )
        if weakest:
            recs.append(_scout_filter_advice(save, weakest, starters, missing_specs))
        return recs

    # Build candidate pool from free agents (live market)
    listings = save.get_transfer_listings(min_skill=72, limit=120)
    # Ensure specialty pools are present (top-by-skill often misses Lurker/2nd Sniper)
    for spec in missing_specs:
        extra = save.get_transfer_listings(min_skill=65, limit=40, tech_role=spec)
        have = {x.nick for x in listings}
        for row in extra:
            if row.nick not in have:
                listings.append(row)
                have.add(row.nick)
    plans = _build_buy_plans(
        save,
        roster,
        starters,
        replace_targets,
        missing_specs,
        listings,
        budget,
        afford_only=True,
    )
    deferred = _build_buy_plans(
        save,
        roster,
        starters,
        replace_targets,
        missing_specs,
        listings,
        {**budget, "available": max(int(budget["available"]), 50000)},
        afford_only=False,
    )

    # Locked watchlist (recent transfers) — never as buy targets
    locked_watch = _locked_watchlist(save, roster, replace_targets, missing_specs)
    for rec in locked_watch[:3]:
        recs.append(rec)

    if plans:
        for plan in _dedupe_plans_by_slot(plans)[:5]:
            recs.append(_plan_to_rec(save, plan, budget, deferred=False))
    else:
        # Show path: sell weak link → then buy
        sale_bits = []
        for out, verdict in replace_targets[:2]:
            ask = save.suggest_sell_fee(out)
            sale_bits.append(f"продать {out.nick} (цель fee ≥{ask:,})")
        deferred_unique = _dedupe_plans_by_slot(deferred)
        for plan in deferred_unique[:4]:
            if any(p["player"].nick == plan["player"].nick for p in plans):
                continue
            recs.append(
                _plan_to_rec(
                    save, plan, budget, deferred=True, sale_hint="; ".join(sale_bits)
                )
            )
        if not deferred_unique:
            recs.append(
                Recommendation(
                    priority="medium",
                    category="scout",
                    title="Сильных доступных целей мало",
                    detail=(
                        "Свободный рынок не дал апгрейда под текущий бюджет/дыры. "
                        "Смягчите фильтры или копите кэш. "
                        "Не берите недавние трансферы из дайджеста — у них лок."
                    ),
                )
            )

    if weakest:
        recs.append(_scout_filter_advice(save, weakest, starters, missing_specs))

    top = save.get_team_standings(5)
    if top:
        recs.append(
            Recommendation(
                priority="low",
                category="scout",
                title="Ориентир топ-рейтинга",
                detail="; ".join(f"{t.tag} r{t.rating}" for t in top),
            )
        )

    return recs


def _spec_attr_label(name: str) -> str:
    return name


def _attr(p: PlayerProfile, key: int) -> float:
    return float(p.map_skills.get(key, 0.0))


def _missing_tech_roles(starters: list[PlayerProfile]) -> list[str]:
    missing: list[str] = []
    for tech, need in LINEUP_TECH_NEEDS:
        have = sum(1 for p in starters if p.covers_tech_role(tech))
        if have < need:
            missing.append(tech)
    return missing


# Back-compat alias used by roster.py
def _missing_specialties(starters: list[PlayerProfile]) -> list[str]:
    return _missing_tech_roles(starters)


def _player_matches_need(player: PlayerProfile, need: str) -> bool:
    if player.covers_tech_role(need):
        return True
    # Attribute fallback when secondary role empty but profile fits
    if need == "AWPer" and _attr(player, A_AWP) >= 14 and player.role == 1:
        return True
    if need == "IGL" and player.is_igl:
        return True
    if need == "Support" and _attr(player, A_GRENADES) >= 14 and player.secondary_role in (-1, 1):
        return player.secondary_role == 1 or _attr(player, A_GRENADES) >= 16
    if need == "Lurker" and player.secondary_role == 2:
        return True
    if need == "Entry" and player.secondary_role == 0:
        return True
    if need == "2nd Sniper" and player.secondary_role == 8:
        return True
    return False


def _filter_for_need(need: str) -> list[str]:
    """In-game scout filter hints for a technical role."""
    if need == "AWPer":
        return ["Роль = AWPer", "AWP ≥ 12"]
    if need == "IGL":
        return ["Роль включает IGL / Лидер ≥ 12"]
    if need == "Support":
        return ["Роль = Support или Rifler+Support", "Гранаты ≥ 12"]
    if need == "Lurker":
        return ["Роль = Lurker или Rifler+Lurker", "Креативность ≥ 11"]
    if need == "Entry":
        return ["Роль = Entry или Rifler+Entry", "Винтовка ≥ 11", "Реакция ≥ 10"]
    if need == "2nd Sniper":
        return ["Роль = 2nd Sniper", "AWP ≥ 10", "Винтовка ≥ 10"]
    if need == "Rifler":
        return ["Роль = Rifler"]
    return [f"Роль = {need}"]


def _replacement_queue(
    save: SaveGame,
    roster: list[PlayerProfile],
    starters: list[PlayerProfile],
) -> list[tuple[PlayerProfile, object]]:
    rows: list[tuple[PlayerProfile, object]] = []
    for p in starters:
        v = evaluate_player(save, p)
        if v.verdict in ("SELL", "REPLACE", "BENCH"):
            rows.append((p, v))
    if not rows:
        weak = pick_weakest_roster_player(roster, starters_only=True)
        if weak:
            rows.append((weak, evaluate_player(save, weak)))
    rows.sort(key=lambda x: x[1].score)
    return rows


def _budget_gate_rec(budget: dict) -> Recommendation:
    mode = budget["mode"]
    label = {
        "freeze": "стоп-покупки",
        "careful": "осторожный режим",
        "normal": "норма",
        "aggressive": "можно усиливаться",
    }.get(mode, mode)
    return Recommendation(
        priority="high" if mode in ("freeze", "careful") else "medium",
        category="scout",
        title=f"Бюджет трансферов: {budget['available']:,} ({label})",
        detail=(
            f"Касса {budget['cash']:,}, резерв ФОТ {budget['reserve']:,}, "
            f"свободно на покупки ~{budget['available']:,}, "
            f"запас ~{budget['runway_months']} мес. "
            f"{'Не тратьте всё на fee — ЗП тоже жрёт runway.' if mode != 'freeze' else ''}"
        ),
        meta={"kind": "budget_gate", **budget},
    )


def _dedupe_plans_by_slot(plans: list[dict]) -> list[dict]:
    """One primary plan per outgoing player; keep runner-up as alt_nick."""
    best_by_out: dict[str, dict] = {}
    alts: dict[str, list[str]] = {}
    ordered = sorted(
        plans,
        key=lambda p: (
            p.get("spec") is not None,
            p.get("gain", 0),
            p.get("power_delta", 0),
            p.get("score", 0),
        ),
        reverse=True,
    )
    for plan in ordered:
        out_nick = plan["replaces"].nick
        if out_nick not in best_by_out:
            best_by_out[out_nick] = plan
            continue
        alts.setdefault(out_nick, []).append(plan["player"].nick)
    out: list[dict] = []
    for plan in best_by_out.values():
        nick = plan["replaces"].nick
        runners = alts.get(nick) or []
        if runners:
            plan = {**plan, "alt_nick": runners[0], "alt_nicks": runners[:2]}
        out.append(plan)
    out.sort(
        key=lambda p: (p.get("spec") is not None, p.get("gain", 0), p.get("power_delta", 0)),
        reverse=True,
    )
    return out


def _build_buy_plans(
    save: SaveGame,
    roster: list[PlayerProfile],
    starters: list[PlayerProfile],
    replace_targets: list[tuple[PlayerProfile, object]],
    missing_specs: list[str],
    listings: list,
    budget: dict,
    *,
    afford_only: bool = True,
) -> list[dict]:
    available = int(budget.get("available") or 0)
    plans: list[dict] = []
    seen: set[str] = set()
    claimed_out: set[str] = set()

    def _affordable(price: int) -> bool:
        if not afford_only:
            return True
        return price <= available

    def _eligible(player: PlayerProfile) -> bool:
        if not player or player.nick in seen:
            return False
        if player.retired:
            return False
        if player.transfer_locked or save.calendar_transfer_lock(player):
            return False
        return True

    # 1) Specialty fills — prefer replacing the weakest who doesn't cover the need
    for spec in missing_specs:
        best = None
        for listing in listings:
            player = save.get_player_by_nick(listing.nick)
            if not _eligible(player):
                continue
            if not _player_matches_need(player, spec):
                continue
            if not _affordable(listing.price):
                continue
            # Pick replace target: weakest without this specialty, else primary
            out = None
            for cand_out, _v in replace_targets:
                if cand_out.nick in claimed_out:
                    continue
                if not cand_out.covers_tech_role(spec):
                    out = cand_out
                    break
            if out is None:
                for cand_out, _v in replace_targets:
                    if cand_out.nick not in claimed_out:
                        out = cand_out
                        break
            if out is None:
                continue
            gain = score_player(player, roster, target_role=out.role)[0]
            loss = score_player(out, roster)[0]
            if gain <= loss + 2:
                continue
            power_delta = _power_delta(save, out, player)
            cand = {
                "player": player,
                "listing": listing,
                "replaces": out,
                "reason": f"закрыть {spec}",
                "spec": spec,
                "gain": gain - loss,
                "power_delta": power_delta,
                "score": gain,
            }
            if best is None or cand["gain"] > best["gain"]:
                best = cand
        if best:
            plans.append(best)
            seen.add(best["player"].nick)
            claimed_out.add(best["replaces"].nick)

    # 2) Straight upgrades for each SELL/REPLACE target (one best each)
    for out, _verdict in replace_targets[:3]:
        if out.nick in claimed_out:
            continue
        loss = score_player(out, roster)[0]
        best = None
        for listing in listings:
            player = save.get_player_by_nick(listing.nick)
            if not _eligible(player):
                continue
            if not _affordable(listing.price):
                continue
            if _attr(out, A_TEAMWORK) < 7 and _attr(player, A_TEAMWORK) < 8:
                continue
            gain = score_player(player, roster, target_role=out.role)[0]
            if gain <= loss + 4:
                continue
            power_delta = _power_delta(save, out, player)
            cand = {
                "player": player,
                "listing": listing,
                "replaces": out,
                "reason": f"апгрейд вместо {out.nick}",
                "spec": None,
                "gain": gain - loss,
                "power_delta": power_delta,
                "score": gain,
            }
            if best is None or cand["gain"] > best["gain"]:
                best = cand
        if best:
            plans.append(best)
            seen.add(best["player"].nick)
            claimed_out.add(out.nick)

    plans.sort(
        key=lambda p: (p.get("spec") is not None, p["gain"], p["power_delta"]),
        reverse=True,
    )
    return plans


def _power_delta(save: SaveGame, out: PlayerProfile, incoming: PlayerProfile) -> float:
    """Rough team_power change if out starter replaced by incoming."""
    return float(incoming.skill - out.skill)


def _locked_watchlist(
    save: SaveGame,
    roster: list[PlayerProfile],
    replace_targets: list[tuple[PlayerProfile, object]],
    missing_specs: list[str],
) -> list[Recommendation]:
    recs: list[Recommendation] = []
    out = replace_targets[0][0] if replace_targets else None
    loss = score_player(out, roster)[0] if out else 0
    budget = save.transfer_spend_budget()
    available = int(budget.get("available") or 0)
    fa_listings = save.get_transfer_listings(min_skill=70, limit=80)

    for listing in save.get_completed_transfers():
        player = save.get_player_by_nick(listing.nick)
        if not player:
            continue
        if not (player.transfer_locked or save.calendar_transfer_lock(player)):
            continue
        unlock = player.transfer_unlock
        useful = False
        reason = "сильный профиль"
        spec_hit = None
        if out:
            gain = score_player(player, roster, target_role=out.role)[0]
            if gain > loss + 5:
                useful = True
                reason = f"апгрейд vs {out.nick}"
        for spec in missing_specs:
            if _player_matches_need(player, spec):
                useful = True
                reason = f"кандидат на {spec}"
                spec_hit = spec
                break
        if not useful:
            continue
        unlock_s = unlock.strftime("%d.%m.%Y") if unlock else "?"

        # Interim FA while waiting for lock (ignore tight budget — note if need sale)
        alt_bit = ""
        best_alt = None
        best_gain = 0.0
        for fl in fa_listings:
            alt = save.get_player_by_nick(fl.nick)
            if not alt or alt.nick == player.nick:
                continue
            if alt.transfer_locked or save.calendar_transfer_lock(alt):
                continue
            if spec_hit and not _player_matches_need(alt, spec_hit):
                # still allow same-role upgrade vs out
                if not (out and _player_matches_need(alt, out.role_label.split("+")[0] if out.role_label else "")):
                    if out and not (
                        (out.role == 2 and alt.role == 2) or (out.role == alt.role)
                    ):
                        continue
            if out:
                g = score_player(alt, roster, target_role=out.role)[0] - loss
            else:
                g = score_player(alt, roster)[0]
            # Prefer affordable, but keep best overall as fallback
            afford_bonus = 5.0 if (not available or fl.price <= available) else 0.0
            score = g + afford_bonus
            if best_alt is None or score > best_gain:
                best_gain = score
                best_alt = (alt, fl, g)
        if best_alt:
            alt, fl, g = best_alt
            whom = f"вместо {out.nick}" if out else "в основу"
            need_sale = available and fl.price > available
            money = (
                f"fee ~{fl.price:,} — сначала продайте слабого (лимит ~{available:,})"
                if need_sale
                else f"fee ~{fl.price:,}, влезает в бюджет"
            )
            alt_bit = (
                f" Пока лок: FA {alt.nick} ({alt.role_label}, TW {alt.language_skill:.0f}, "
                f"{money}) {whom}."
            )
        else:
            alt_bit = " Пока лок: ищите FA с нужной ролью / высоким Teamwork."

        recs.append(
            Recommendation(
                priority="medium",
                category="scout",
                title=f"Ждать {player.nick} до {unlock_s}",
                detail=(
                    f"Не офферить сейчас. {reason}.{alt_bit}"
                ),
                meta={
                    "nick": player.nick,
                    "locked": True,
                    "unlock": unlock_s,
                    "watchlist": True,
                    "alt": best_alt[0].nick if best_alt else None,
                },
            )
        )
        if len(recs) >= 4:
            break
    return recs


def _plan_to_rec(
    save: SaveGame,
    plan: dict,
    budget: dict,
    *,
    deferred: bool = False,
    sale_hint: str = "",
) -> Recommendation:
    player: PlayerProfile = plan["player"]
    listing = plan["listing"]
    replaces: PlayerProfile = plan["replaces"]
    roster = save.get_roster()
    chance = save.estimate_transfer_accept_chance(
        player,
        offer_fee=listing.price or player.market_value,
        offer_salary=listing.salary or player.salary,
    )
    fair = save.suggest_buy_fee(player) or listing.price
    alt = plan.get("alt_nick")
    why = (
        f"Лучший на слот {replaces.nick}: +{plan['gain']:.0f} к оценке"
        + (f", запасной {alt}" if alt else "")
        + "."
    )

    d = float(plan.get("power_delta") or 0)
    if deferred:
        prefix = "После продажи"
        action = (
            (f"Сначала: {sale_hint}. " if sale_hint else "")
            + f"Потом оффер {player.nick}."
        )
        priority = "medium"
    else:
        prefix = "Цель"
        action = f"Открыть переговоры · шанс ~{chance}%."
        if listing.price > budget["available"]:
            action = "Дорого для резерва — копите или продайте слабого."
        elif budget["mode"] == "careful":
            action = "Один точечный трансфер, не жгите кассу."
        priority = "high"

    title_role = plan.get("spec") or player.role_label
    return Recommendation(
        priority=priority,
        category="scout",
        title=(
            f"{prefix}: {player.nick} ({title_role}) → вместо {replaces.nick}"
            + (f" · ~{chance}%" if not deferred else "")
        ),
        detail=(
            f"{why} {explain_player_score(player, roster, target_role=replaces.role, short=True)}. "
            f"Fee ~{listing.price:,} (справедл. ~{fair:,}), ЗП {listing.salary:,}. "
            f"Сила основы {d:+.0f} skill. {action}"
        ),
        meta={
            "nick": player.nick,
            "replaces": replaces.nick,
            "reason": plan["reason"],
            "spec": plan.get("spec"),
            "chance": chance,
            "score": round(plan["score"], 1),
            "gain": round(plan["gain"], 1),
            "price": listing.price,
            "fair_fee": fair,
            "locked": False,
            "deferred": deferred,
            "power_delta": round(d, 1),
            "alt": alt,
            "primary": True,
        },
    )


def _scout_filter_advice(
    save: SaveGame,
    weakest: PlayerProfile,
    starters: list[PlayerProfile],
    missing_specs: list[str],
) -> Recommendation:
    """Concrete in-game scout filter ranges based on roster gaps."""
    avg_skill = sum(p.skill for p in starters) / max(len(starters), 1)
    skill_min = max(int(weakest.skill) + 3, int(avg_skill) + 2, 50)
    rifle_min = max(10, int(_attr(weakest, A_RIFLE)) + 1)
    tw_min = max(9, int(_attr(weakest, A_TEAMWORK)) + 1)
    end_min = max(8, int(_attr(weakest, A_ENDURANCE)) + 2)

    snap = save.get_budget_snapshot()
    budget = save.transfer_spend_budget()
    price_max = max(5000, min(int(budget["available"] or snap.cash // 4), 40000))
    sal_max = max(4000, min(int(snap.monthly_salaries * 0.25) + 2000, 15000))

    filters = [
        "Клуб: без клуба / свободный агент",
        f"Навык (Skill) ≥ {skill_min}",
        f"Винтовка ≥ {rifle_min}",
        f"Командная работа ≥ {tw_min}",
        f"Выносливость ≥ {end_min}",
        f"Зарплата 0–{sal_max:,}",
        f"Цена 0–{price_max:,}",
        "Возраст 16–26 (потенциал) или шире",
    ]
    for spec in missing_specs:
        filters.extend(_filter_for_need(spec))

    weak_attrs = []
    for key, label in (
        (A_ENDURANCE, "Выносливость"),
        (A_HEALTH, "Иммунитет"),
        (A_VISION, "Восприятие"),
        (A_RESILIENCE, "Стрессоустойчивость"),
        (A_TEAMWORK, "Командная работа"),
        (A_LEADER, "Лидер"),
        (A_SKILL, "Навык"),
    ):
        vals = [_attr(p, key) for p in starters if key in p.map_skills]
        if vals and sum(vals) / len(vals) < 9:
            weak_attrs.append(label)

    note = ""
    if weak_attrs:
        note = f" В основе проседают: {', '.join(weak_attrs)} — поднимите эти ползунки."

    return Recommendation(
        priority="high",
        category="scout",
        title="Фильтры скаутинга (как в игре)",
        detail=(
            f"Откройте Скаутинг → Фильтры. Для замены {weakest.nick} ({weakest.role_label}): "
            + "; ".join(dict.fromkeys(filters))
            + ". Технические роли в UI: IGL, AWPer, Rifler, Support, Lurker, 2nd Sniper "
            "(часто комбинации Rifler+…). "
            f"Ментальное: Дружелюбие = низкая конфликтность.{note}"
        ),
        meta={
            "kind": "filters",
            "skill_min": skill_min,
            "price_max": price_max,
            "salary_max": sal_max,
            "missing_specs": missing_specs,
        },
    )
