from __future__ import annotations

from collections import Counter

from ..models import PlayerProfile
from ..save_loader import PLAYER_ATTR_NAMES, role_name

# Attribute indices — SlotData order = in-game profile panels (verified)
A_SKILL, A_AWP, A_RIFLE, A_PISTOL = 0, 1, 2, 3
A_GRENADES, A_CREATIVITY, A_CLUTCH, A_TACTIC = 4, 5, 6, 7
A_LEADER, A_TEAMWORK, A_MORALE, A_CONFLICT = 8, 9, 10, 11
A_PRODUCTIVITY, A_RESILIENCE, A_LOYALTY = 12, 13, 14
A_REACTION, A_VISION, A_HEALTH, A_STRENGTH, A_ENDURANCE = 15, 16, 17, 18, 19

TECHNICAL = (A_SKILL, A_AWP, A_RIFLE, A_PISTOL, A_GRENADES, A_CREATIVITY, A_CLUTCH, A_TACTIC)
MENTAL = (A_LEADER, A_TEAMWORK, A_MORALE, A_CONFLICT, A_PRODUCTIVITY, A_RESILIENCE, A_LOYALTY)
PHYSICAL = (A_REACTION, A_VISION, A_HEALTH, A_STRENGTH, A_ENDURANCE)

ROLE_ATTR_WEIGHTS: dict[int, dict[int, float]] = {
    # Keys = primary field[18] (1 AWPer, 2 Rifler) + legacy simplified ids
    1: {A_AWP: 2.2, A_SKILL: 1.4, A_REACTION: 1.2, A_CLUTCH: 1.0},  # AWPer
    2: {A_RIFLE: 1.8, A_SKILL: 1.5, A_PISTOL: 1.1, A_TACTIC: 1.0},  # Rifler
    0: {A_AWP: 2.2, A_SKILL: 1.4, A_REACTION: 1.2, A_CLUTCH: 1.0},  # legacy AWP
    3: {A_GRENADES: 2.0, A_TACTIC: 1.5, A_TEAMWORK: 1.3, A_SKILL: 1.0},  # Support
    4: {A_LEADER: 2.2, A_TACTIC: 1.8, A_TEAMWORK: 1.4, A_SKILL: 1.0},  # IGL
    5: {A_CREATIVITY: 1.8, A_CLUTCH: 1.5, A_RIFLE: 1.2, A_SKILL: 1.1},  # Lurker
}


def _weight_role_id(player: PlayerProfile, target_role: int | None = None) -> int:
    """Pick weight table key from target or player's primary/secondary."""
    if target_role is not None and target_role in ROLE_ATTR_WEIGHTS:
        return target_role
    if player.role == 1:
        return 1
    if player.secondary_role == 1:
        return 3
    if player.secondary_role == 2:
        return 5
    if player.is_igl:
        return 4
    if player.secondary_role == 0:
        return 2  # entry-leaning rifler weights
    return 2 if player.role == 2 else player.role



def _attr(player: PlayerProfile, key: int) -> float:
    return float(player.map_skills.get(key, 0.0))


def _avg(player: PlayerProfile, keys: tuple[int, ...]) -> float:
    vals = [_attr(player, k) for k in keys if k in player.map_skills]
    return sum(vals) / len(vals) if vals else 0.0


def language_bonus(player: PlayerProfile, roster: list[PlayerProfile]) -> tuple[float, str]:
    """Chemistry proxy: Teamwork + Conflict + nationality fit (not a real language field)."""
    if not roster:
        return 0.0, "нет состава для сравнения"

    notes: list[str] = []
    score = 0.0
    tw = _attr(player, A_TEAMWORK) or player.language_skill
    conflict = _attr(player, A_CONFLICT)

    if tw >= 12:
        score += 12.0
        notes.append(f"сильный teamwork ({tw:.0f})")
    elif tw >= 9:
        score += 6.0
        notes.append(f"нормальный teamwork ({tw:.0f})")
    elif tw >= 6:
        score += 1.0
        notes.append(f"слабый teamwork ({tw:.0f})")
    else:
        score -= 6.0
        notes.append(f"критично слабый teamwork ({tw:.0f})")

    if conflict >= 14:
        score -= 8.0
        notes.append(f"высокий Conflict ({conflict:.0f}) — риск токсичности")
    elif conflict >= 11:
        score -= 3.0
        notes.append(f"Conflict {conflict:.0f}")
    elif 0 < conflict <= 6:
        score += 3.0
        notes.append(f"низкий Conflict ({conflict:.0f})")

    countries = [p.country for p in roster if p.country and p.nick != player.nick]
    if player.country and countries:
        counts = Counter(countries)
        majority, maj_n = counts.most_common(1)[0]
        share = maj_n / len(countries)
        same = sum(1 for c in countries if c == player.country)
        if player.country == majority and share >= 0.4:
            score += 10.0
            notes.append(f"совпадает с ядром ({majority})")
        elif same >= 1:
            score += 4.0
            notes.append(f"есть земляки ({player.country})")
        elif share >= 0.5:
            score -= 10.0
            notes.append(f"разрыв: {player.country} vs ядро {majority}")
        else:
            score -= 2.0
            notes.append("состав мультинациональный — teamwork критичен")

    roster_tw = [
        (_attr(p, A_TEAMWORK) or p.language_skill)
        for p in roster
        if p.nick != player.nick
    ]
    if roster_tw:
        avg_tw = sum(roster_tw) / len(roster_tw)
        if tw + 2 < avg_tw:
            score -= 5.0
            notes.append(f"ниже среднего teamwork состава ({avg_tw:.0f})")
        elif tw > avg_tw + 2:
            score += 4.0
            notes.append("подтянет командную сплочённость")

    return score, "; ".join(notes) if notes else "нет данных по химии"


def status_modifier(player: PlayerProfile) -> tuple[float, str]:
    """Score impact from MentalStatusType + PhysicalStatusType."""
    mental = player.status
    mname = player.status_name or f"#{mental}"
    phys = getattr(player, "physical_status", 4)
    pname = getattr(player, "physical_status_name", "") or f"физ #{phys}"

    mental_table = {
        0: (-18.0, f"статус: {mname} — критичная мораль"),
        1: (-14.0, f"статус: {mname} — выгорание, снизьте нагрузку"),
        2: (-10.0, f"статус: {mname} — риск ошибок"),
        3: (-12.0, f"статус: {mname} — мораль/замена"),
        4: (-6.0, f"статус: {mname} — после поражения, следить"),
        5: (2.0, f"статус: {mname}"),  # Focused / Сосред.
        6: (4.0, f"статус: {mname}"),
        7: (6.0, f"статус: {mname}"),
        8: (8.0, f"статус: {mname}"),
        9: (10.0, f"статус: {mname}"),
    }
    score, note = mental_table.get(mental, (0.0, f"статус: {mname}"))

    if phys in (0, 1):  # injured / sick
        score -= 20.0 if phys == 0 else 18.0
        note = f"физика: {pname} — не готов к игре; {note}"
    elif phys == 2:
        score -= 8.0
        note = f"физика: {pname}; {note}"
    elif phys == 3:
        note = f"физика: {pname}; {note}"

    return score, note


def attr_profile_bonus(
    player: PlayerProfile,
    *,
    target_role: int | None = None,
) -> tuple[float, str]:
    """Score technical / mental / physical blocks + role-weighted attrs."""
    if not player.map_skills:
        return 0.0, "нет атрибутов"

    tech = _avg(player, TECHNICAL)
    mental = _avg(player, MENTAL)
    physical = _avg(player, PHYSICAL)
    # Conflict is inverted in mental average already as raw value — soft-correct:
    # high conflict hurts; we already penalize in language_bonus.

    role = _weight_role_id(player, target_role)
    weights = ROLE_ATTR_WEIGHTS.get(role, {A_SKILL: 1.5, A_RIFLE: 1.2})
    weighted = 0.0
    wsum = 0.0
    for key, w in weights.items():
        if key in player.map_skills:
            weighted += _attr(player, key) * w
            wsum += w
    role_fit = weighted / wsum if wsum else tech

    endurance = _attr(player, A_ENDURANCE)
    leader = _attr(player, A_LEADER)
    skill_attr = _attr(player, A_SKILL)

    score = tech * 1.1 + mental * 0.7 + physical * 0.6 + role_fit * 1.4
    notes = [
        f"тех {tech:.1f}",
        f"мент {mental:.1f}",
        f"физ {physical:.1f}",
        f"роль-фит {role_fit:.1f}",
    ]
    if endurance and endurance < 7:
        score -= 4.0
        notes.append(f"слабая выносливость ({endurance:.1f})")
    if leader >= 12:
        notes.append(f"лидерство {leader:.1f}")
    if skill_attr:
        notes.append(f"Skill-атр {skill_attr:.1f}")

    # Highlight strongest / weakest named attrs
    named = {k: v for k, v in player.map_skills.items() if k in PLAYER_ATTR_NAMES}
    if named:
        strong_k = max(named, key=named.get)
        weak_k = min(named, key=named.get)
        notes.append(
            f"сильный {PLAYER_ATTR_NAMES[strong_k]} {named[strong_k]:.1f}, "
            f"слабый {PLAYER_ATTR_NAMES[weak_k]} {named[weak_k]:.1f}"
        )

    return score / 3.5, "; ".join(notes)


def map_fit_bonus(player: PlayerProfile, target_map: int | None = None) -> tuple[float, str]:
    """Deprecated alias: record[14] is attributes, not maps. Kept for call sites."""
    return attr_profile_bonus(player)


def score_player(
    player: PlayerProfile,
    roster: list[PlayerProfile],
    *,
    target_role: int | None = None,
    target_map: int | None = None,
    budget: int | None = None,
) -> tuple[float, dict[str, float]]:
    role_score = 0.0
    if target_role is not None:
        if player.role == target_role:
            role_score = 15.0
        elif player.role >= 0:
            role_score = 4.0

    chem_score, _ = language_bonus(player, roster)
    attr_score, _ = attr_profile_bonus(player, target_role=target_role)
    status_score, _ = status_modifier(player)

    value_penalty = 0.0
    if budget and player.salary > budget:
        value_penalty = min(20.0, (player.salary - budget) / max(budget, 1) * 10)

    bench_penalty = 0.0
    if player.is_bench and player.skill < 45:
        bench_penalty = 3.0

    # PR (overall field) is soft; form/skill field is primary
    total = (
        player.skill * 0.45
        + player.overall * 0.08
        + player.potential * 1.5
        + role_score
        + chem_score
        + attr_score
        + status_score
        - value_penalty
        - bench_penalty
        + player.morale * 0.05
        + _attr(player, A_LEADER) * 0.35
    )

    breakdown = {
        "skill": player.skill,
        "role": role_score,
        "language": chem_score,
        "maps": attr_score,
        "attrs": attr_score,
        "status": status_score,
        "morale": float(player.morale),
        "potential": float(player.potential),
        "pr": float(player.overall),
    }
    return total, breakdown


def pick_weakest_roster_player(
    roster: list[PlayerProfile],
    *,
    target_map: int | None = None,
    starters_only: bool = False,
) -> PlayerProfile | None:
    pool = [p for p in roster if p.is_starter] if starters_only else roster
    if not pool:
        pool = roster
    if not pool:
        return None
    scored = [
        (score_player(p, roster, target_map=target_map)[0], p)
        for p in pool
    ]
    scored.sort(key=lambda x: x[0])
    return scored[0][1]


def explain_player_score(
    player: PlayerProfile,
    roster: list[PlayerProfile],
    *,
    target_role: int | None = None,
    target_map: int | None = None,
    short: bool = False,
) -> str:
    total, breakdown = score_player(
        player, roster, target_role=target_role, target_map=target_map
    )
    chem_note = language_bonus(player, roster)[1]
    attr_note = attr_profile_bonus(player, target_role=target_role)[1]
    status_note = status_modifier(player)[1]
    slot = "основа" if player.is_starter else ("запас" if player.is_bench else "состав")
    lock = ""
    if player.transfer_locked and player.transfer_unlock:
        lock = f" Лок переговоров до {player.transfer_unlock.strftime('%d.%m.%Y')}."
    age = f", {player.age} лет" if player.age else ""
    if short:
        # One compact line for overlay / scout cards
        bits = [
            f"оценка {total:.0f}",
            f"skill {breakdown['skill']:.0f}",
            f"PR {breakdown['pr']:.0f}",
            player.role_label,
        ]
        if player.age:
            bits.append(f"{player.age}л")
        # Keep only the strongest attr hint before first ';'
        tip = (attr_note or "").split(";")[0].strip()
        if tip:
            bits.append(tip)
        return ", ".join(bits)
    return (
        f"Оценка {total:.1f} | форма/skill {breakdown['skill']:.0f}, PR {breakdown['pr']:.0f}, "
        f"роль {player.role_label}, {slot}{age}; {attr_note}; {chem_note}. "
        f"{status_note}, мораль {player.morale}.{lock}"
    )
