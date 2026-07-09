from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from statistics import median
from typing import Optional

from ..models import PlayerProfile, StaffProfile
from ..save_loader import SaveGame, role_name
from ..staff_types import STAFF_TYPE_NAMES, staff_role_name
from .player_eval import explain_player_score, language_bonus, score_player, status_modifier

# Role-critical skill keys by StaffRole bit
ROLE_SKILL_KEYS: dict[int, list[int]] = {
    1: [26, 27, 5, 1, 0, 2, 4, 6],  # Coach
    2: [20, 21, 10, 14, 12],  # Physio
    4: [22, 23, 24, 12, 17],  # Scout
    8: [0, 1, 2, 3, 4, 5, 6, 7, 10, 11, 12, 14, 17, 25],  # Psychologist
    16: [22, 23, 24, 12, 17],  # Analyst
    32: [28, 30, 31, 10, 14],  # PR Manager
    64: [29, 34, 14, 11, 17],  # CFO
    128: [30, 31, 37, 11, 14],  # Lawyer
    256: [32, 14, 11, 17],  # Event Manager
    512: [34, 35, 36, 37, 38, 10],  # CEO
}

SKILL_LABELS: dict[int, str] = {
    0: "ментал",
    1: "мотивация",
    2: "стресс",
    3: "фокус",
    4: "командность",
    5: "лидерство",
    6: "адаптация",
    7: "дисциплина",
    10: "общение",
    11: "организация",
    12: "аналитика",
    13: "тактика",
    14: "менеджмент",
    17: "опыт",
    20: "восстановление",
    21: "травмы",
    22: "разбор T",
    23: "разбор CT",
    24: "скаут соперника",
    25: "психология",
    26: "тренировки",
    27: "развитие",
    28: "PR / публичность",
    29: "финансы / CFO",
    30: "юридическое",
    31: "переговоры / право",
    32: "ивенты",
    34: "финансы",
    35: "спонсоры",
    36: "стратегия",
    37: "переговоры",
    38: "бренд",
}


@dataclass
class PersonVerdict:
    key: str
    name: str
    kind: str  # player / staff
    role: str
    verdict: str  # KEEP / RENEGOTIATE / REPLACE / SELL / BENCH / TRAIN / DELAY
    priority: str
    score: float
    summary: str
    reasons: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    market_note: str = ""
    salary: int = 0
    overall: float = 0.0
    meta: dict = field(default_factory=dict)

    def as_text(self) -> str:
        bits = [
            f"ВЕРДИКТ: {self.verdict}.",
            self.summary,
        ]
        if self.reasons:
            bits.append("Почему: " + "; ".join(self.reasons[:5]) + ".")
        if self.actions:
            bits.append("Что делать: " + " ".join(self.actions[:4]))
        if self.market_note:
            bits.append(self.market_note)
        return " ".join(bits)


def evaluate_staff_member(save: SaveGame, person: StaffProfile) -> PersonVerdict:
    role = staff_role_name(person.staff_type)
    # CEO (bit 512) = the human manager / board avatar — not a replaceable hire
    if person.staff_type & 512 and not (person.staff_type & ~512):
        return PersonVerdict(
            key=person.uid,
            name=person.display_name or save.manager_name or "CEO",
            kind="staff",
            role="CEO (вы)",
            verdict="KEEP",
            priority="low",
            score=float(person.overall or 50),
            summary=(
                f"{person.display_name or 'CEO'} — это вы (генеральный директор). "
                "Заменить нельзя. Для финансов нужен CFO, не новый CEO."
            ),
            reasons=["CEO = менеджер игрока, не наёмный штат"],
            actions=["Наймите финансового директора (CFO), если бюджет буксует."],
            meta={"ceo_is_player": True, "uid": person.uid},
        )

    salary = person.salary or _staff_salary(save, person.uid)
    contract_end = _staff_contract_end(save, person.uid)
    days_left = None
    if contract_end and save.current_date:
        days_left = (contract_end.date() - save.current_date.date()).days

    role_skill = _role_skill_score(person)
    peers = _peer_overalls(save, person.staff_type)
    peer_med = median(peers) if peers else 50.0
    better_free = _count_better_unemployed(save, person)
    redundant = _is_redundant(save, person)

    # Score 0-100ish
    score = (
        person.overall * 0.55
        + role_skill * 2.5
        + (10 if not redundant else -8)
        - min(15, better_free * 0.4)
    )
    if days_left is not None and days_left < 45:
        score -= 5

    reasons: list[str] = []
    actions: list[str] = []
    reasons.append(f"OVR {person.overall:.0f} vs медиана роли {peer_med:.0f}")
    reasons.append(f"профильный скилл ~{role_skill:.1f}")
    if salary:
        reasons.append(f"зарплата {salary:,}")
    if days_left is not None:
        reasons.append(f"контракт ещё {days_left} дн." if days_left >= 0 else "контракт истёк")
    if redundant:
        reasons.append("роль уже закрыта более сильным коллегой")
    if better_free:
        reasons.append(f"на рынке без клуба сильнее: {better_free}")

    # Verdict logic
    # Fresh hire lock: cannot fire/transfer yet — don't scream REPLACE
    locked = bool(getattr(person, "transfer_locked", False))
    unlock = getattr(person, "transfer_unlock", None)
    if locked and unlock and save.current_date:
        unlock_s = unlock.strftime("%d.%m.%Y")
        if person.overall < 70:
            verdict = "DELAY"
            priority = "medium"
            summary = (
                f"{person.display_name} ({role}, OVR {person.overall:.0f}) — слабее рынка, "
                f"но лок до {unlock_s}: уволить/продать нельзя. Не продлевайте ЗП; "
                f"готовьте замену к разлоку."
            )
            actions.append(f"До {unlock_s} — только ждать / не улучшать контракт.")
            if better_free:
                actions.append(f"К разлоку: наймите сильнее (на рынке {better_free}+).")
            reasons.append(f"лок штата до {unlock_s}")
        else:
            verdict = "KEEP"
            priority = "low"
            summary = (
                f"{person.display_name} — нормальный {role}. Лок до {unlock_s}."
            )
            actions.append("Держать, лок не трогать.")
    elif person.overall < 40 or (redundant and person.overall < 70):
        verdict = "REPLACE"
        priority = "high"
        summary = (
            f"{person.display_name} ({role}) слабо полезен для клуба — "
            f"не раздувайте контракт, ищите замену."
        )
        actions.append("В разговоре — мягко отложить или отказать в улучшении.")
        actions.append("Откройте рынок штата и наймите OVR заметно выше.")
        if days_left is not None and days_left < 60:
            actions.append("Дождитесь окончания контракта и не продлевайте.")
    elif redundant and person.overall < 85:
        verdict = "DELAY" if person.overall >= 55 else "REPLACE"
        priority = "high"
        summary = (
            f"{person.display_name} дублирует уже сильную позицию в штабе. "
            f"Держать до конца контракта можно, повышать условия — нет."
        )
        actions.append("Ответ: отложить обсуждение / сослаться на бюджет клуба.")
        if better_free:
            actions.append(f"На рынке {better_free}+ свободных сильнее — готовьте замену.")
        if days_left is not None and days_left <= 45:
            actions.append("Контракт скоро кончится — спокойно отпустите, не продлевайте.")
    elif person.overall < 55 or person.overall + 8 < peer_med:
        verdict = "REPLACE" if better_free >= 5 else "DELAY"
        priority = "high"
        summary = (
            f"{person.display_name} ниже рынка по роли {role}. "
            f"Улучшать условия сейчас невыгодно."
        )
        actions.append("Ответ: отложить обсуждение контракта.")
        if better_free:
            actions.append(f"Есть {better_free}+ свободных сильнее — можно заменить.")
    elif days_left is not None and 0 <= days_left <= 40 and person.overall >= 70 and not redundant:
        verdict = "RENEGOTIATE"
        priority = "high"
        summary = (
            f"{person.display_name} полезен ({role}, OVR {person.overall:.0f}), "
            f"контракт скоро кончается — продлевайте на разумных условиях."
        )
        actions.append("Согласитесь обсудить детали, но не переплачивайте.")
    elif person.overall >= 75 and not redundant:
        verdict = "KEEP"
        priority = "medium"
        summary = (
            f"{person.display_name} — сильный {role}. Держать и при нужде улучшать контракт."
        )
        actions.append("Можно позитивно ответить на просьбу о пересмотре.")
    elif person.overall >= 60:
        # Average keeper: keep body, but do NOT upgrade pay if market is deep
        if better_free >= 10 or (days_left is not None and days_left <= 45):
            verdict = "DELAY"
            priority = "medium"
            summary = (
                f"{person.display_name} среднего уровня. "
                f"Можно доиграть контракт, но апгрейд ЗП невыгоден "
                f"(рынок глубже: {better_free} свободных сильнее)."
            )
            actions.append("В чате — отложить / нейтральный отказ от улучшения.")
            if days_left is not None and days_left <= 45:
                actions.append("Через ~месяц решите: продлить дёшево или заменить.")
        else:
            verdict = "KEEP"
            priority = "medium"
            summary = (
                f"{person.display_name} среднего+ уровня. Держать без жирного апгрейда."
            )
            actions.append("Минимальный компромисс или отложить, если просит много.")
    else:
        verdict = "REPLACE"
        priority = "high"
        summary = f"{person.display_name} не тянет роль {role}."
        actions.append("Не улучшайте контракт. Ищите замену.")

    market_note = ""
    shortlist = _staff_market_shortlist(save, person, limit=4) if not locked else []
    if better_free and not locked:
        market_note = (
            f"Рынок: {better_free} свободных с OVR выше "
            f"({person.overall:.0f}+) на эту роль."
        )
    if shortlist and verdict in ("REPLACE", "DELAY", "SELL"):
        lines = [_format_staff_candidate(c, person) for c in shortlist]
        market_note = (market_note + " " if market_note else "") + (
            "Кого брать: " + " || ".join(lines)
        )
    if locked and unlock:
        market_note = (
            (market_note + " " if market_note else "")
            + f"Лок до {unlock.strftime('%d.%m.%Y')} — замену готовить, не увольнять сейчас."
        )

    top_skills = sorted(person.skills.items(), key=lambda x: x[1], reverse=True)[:4]
    skill_txt = ", ".join(
        f"{SKILL_LABELS.get(k, f'#{k}')}:{v:.0f}" for k, v in top_skills
    )
    if skill_txt:
        reasons.append(f"топ {skill_txt}")

    return PersonVerdict(
        key=person.uid,
        name=person.display_name,
        kind="staff",
        role=role,
        verdict=verdict,
        priority=priority,
        score=round(score, 1),
        summary=summary,
        reasons=reasons,
        actions=actions,
        market_note=market_note,
        salary=salary,
        overall=person.overall,
        meta={
            "days_left": days_left,
            "redundant": redundant,
            "better_free": better_free,
            "peer_median": round(peer_med, 1),
            "role_skill": round(role_skill, 1),
            "locked": locked,
            "unlock": unlock.strftime("%d.%m.%Y") if unlock and locked else None,
            "shortlist": [
                {
                    "name": c.display_name,
                    "overall": c.overall,
                    "country": c.country,
                    "salary": c.salary,
                    "uid": c.uid,
                }
                for c in shortlist
            ],
        },
    )


def evaluate_player(save: SaveGame, player: PlayerProfile) -> PersonVerdict:
    roster = save.get_roster()
    total, _ = score_player(player, roster)
    avg = (
        sum(score_player(p, roster)[0] for p in roster) / len(roster) if roster else total
    )
    lang_note = language_bonus(player, roster)[1]
    status_note = status_modifier(player)[1]
    slot = "основа" if player.is_starter else ("запас" if player.is_bench else "состав")

    from .player_eval import attr_profile_bonus, _avg, TECHNICAL

    attr_note = attr_profile_bonus(player, target_role=player.role)[1]
    # Team comparison like in-game bar (avg technical attrs among starters first)
    starters = [p for p in roster if p.is_starter] or roster
    tech_avgs = []
    for p in starters:
        if p.map_skills:
            tech_avgs.append((_avg(p, TECHNICAL), p.nick))
    tech_avgs.sort(reverse=True)
    team_rank = next((i + 1 for i, (_, n) in enumerate(tech_avgs) if n == player.nick), None)
    team_tech = next((v for v, n in tech_avgs if n == player.nick), 0.0)
    # Also rank by form/skill field (UI «команда» often tracks this closely)
    skill_rank_pool = sorted(starters, key=lambda p: p.skill, reverse=True)
    skill_rank = next(
        (i + 1 for i, p in enumerate(skill_rank_pool) if p.nick == player.nick), None
    )

    reasons = [
        f"оценка {total:.1f} (средняя состава {avg:.1f})",
        f"форма {player.skill:.0f}, PR {player.overall:.0f}, роль {player.role_label}, {slot}",
        f"ментал {player.status_name} (~{player.morale}%), физика {player.physical_status_name}",
        attr_note,
        lang_note,
        f"зарплата {player.salary:,}",
    ]
    if team_rank:
        reasons.append(f"в основе по тех.атрибутам #{team_rank} (~{team_tech:.1f})")
    if skill_rank:
        reasons.append(f"по форме/skill в основе #{skill_rank}")
    actions: list[str] = []

    is_key = (
        team_rank == 1
        or skill_rank == 1
        or (team_rank is not None and team_rank <= 2)
        or (skill_rank is not None and skill_rank <= 2)
        or total >= avg + 8
    )

    if player.physical_status in (0, 1):
        verdict, priority = "TRAIN", "high"
        summary = (
            f"{player.nick} не готов ({player.physical_status_name}) — "
            f"лечение/отдых, не основа."
        )
        actions.append("Уберите из старта. Физио + отдых.")
    elif player.status <= 2 and total < avg:
        verdict, priority = "SELL", "high"
        summary = f"{player.nick} токсичен по морали и слаб по вкладу — продавать/заменять."
        actions.append("Ищите покупателя или замену роли.")
    elif player.status <= 3 and total < avg - 3:
        verdict, priority = "REPLACE", "medium"
        summary = f"{player.nick} в плохом ментальном состоянии и ниже среднего."
        actions.append("Психолог / разговор / ротация, иначе искать замену.")
    elif player.is_starter and total < avg - 5:
        verdict, priority = "REPLACE", "high"
        summary = f"{player.nick} тянет основу вниз."
        actions.append("Ротация с запаса или трансфер на роль " + player.role_label + ".")
    elif player.is_bench and total > avg + 3:
        verdict, priority = "KEEP", "high"
        summary = f"{player.nick} на запасе сильнее части основы — ставьте в старт."
        actions.append("Ротация в основу на ближайший матч.")
    elif is_key:
        verdict, priority = "KEEP", "medium"
        summary = f"{player.nick} — ключевой. Держать и продлевать."
        actions.append("В контрактных разговорах можно идти навстречу.")
    elif total >= avg - 3 or (team_rank and team_rank <= 3):
        verdict, priority = "KEEP", "low"
        summary = f"{player.nick} нормальный {slot}. Следить за формой и выносливостью."
        actions.append("Точечные тренировки на слабые атрибуты (Endurance / роль).")
    else:
        verdict, priority = "SELL", "medium"
        summary = f"{player.nick} ниже уровня клуба."
        actions.append("Продажа или жёсткая ротация.")

    endu = player.map_skills.get(19, 0.0)
    if player.is_starter and endu and endu < 7:
        actions.append(f"Выносливость {endu:.1f} — снизьте нагрузку / работа с физио.")

    if player.transfer_locked and player.transfer_unlock:
        reasons.append(
            f"лок переговоров до {player.transfer_unlock.strftime('%d.%m.%Y')}"
        )

    return PersonVerdict(
        key=player.nick,
        name=player.nick,
        kind="player",
        role=player.role_label,
        verdict=verdict,
        priority=priority,
        score=round(total, 1),
        summary=summary,
        reasons=reasons,
        actions=actions,
        salary=player.salary,
        overall=player.overall,
        meta={
            "slot": slot,
            "morale": player.morale,
            "status": player.status_name,
            "team_rank": team_rank,
            "skill_rank": skill_rank,
            "tech_avg": round(team_tech, 1),
        },
    )


def evaluate_person(save: SaveGame, key: str) -> Optional[PersonVerdict]:
    staff = save.get_staff_by_uid(key)
    if staff:
        return evaluate_staff_member(save, staff)
    staff = save.get_staff_by_name(key)
    if staff:
        return evaluate_staff_member(save, staff)
    player = save.get_player_by_nick(key)
    if player:
        return evaluate_player(save, player)
    return None


def evaluate_all_people(save: SaveGame) -> list[PersonVerdict]:
    out: list[PersonVerdict] = []
    for person in save.get_staff(team_only=True):
        out.append(evaluate_staff_member(save, person))
    for player in save.get_roster():
        out.append(evaluate_player(save, player))
    order = {"REPLACE": 0, "SELL": 1, "RENEGOTIATE": 2, "BENCH": 3, "TRAIN": 4, "DELAY": 5, "KEEP": 6}
    out.sort(key=lambda v: (order.get(v.verdict, 9), -v.score))
    return out


def choice_for_verdict(verdict: str, choices: list) -> str:
    texts = [c.text if hasattr(c, "text") else str(c) for c in choices]
    if not texts:
        return "выберите в игре"
    low = [t.lower() for t in texts]

    def find(*needles: str) -> str | None:
        for i, t in enumerate(low):
            if any(n in t for n in needles):
                return texts[i]
        return None

    def wrap(t: str) -> str:
        return "«" + t + "»"

    if verdict in ("KEEP", "RENEGOTIATE"):
        hit = find("конечно", "давайте", "соглас", "улучш", "без проблем", "да")
        return wrap(hit or texts[0])
    if verdict in ("REPLACE", "SELL", "DELAY"):
        # Prefer soft delay / loan over accidental starter promise
        hit = find(
            "аренд",
            "рассмотр",
            "потерп",
            "время придёт",
            "когда придёт",
            "позже",
            "время",
            "в целом",
            "понял",
            "стабильности",
        )
        return wrap(hit or texts[min(1, len(texts) - 1)])
    if verdict == "TRAIN":
        hit = find("понимаю", "жаль", "выздор", "поддерж", "отдых")
        return wrap(hit or texts[0])
    return wrap(texts[0])


def _role_skill_score(person: StaffProfile) -> float:
    keys: list[int] = []
    for bit, skill_keys in ROLE_SKILL_KEYS.items():
        if person.staff_type & bit:
            keys.extend(skill_keys)
    if not keys:
        vals = list(person.skills.values())
        return median(vals) if vals else 0.0
    vals = [person.skills.get(k, 0.0) for k in keys]
    # Prefer the dedicated role key if present
    dedicated = {
        1: 26,
        2: 20,
        4: 24,
        8: 25,
        16: 24,
        32: 28,
        64: 29,
        128: 30,
        256: 32,
        512: 34,
    }
    for bit, key in dedicated.items():
        if key is not None and person.staff_type & bit and key in person.skills:
            return person.skills[key]
    return median(vals) if vals else 0.0


def _peer_overalls(save: SaveGame, staff_type: int) -> list[float]:
    out: list[float] = []
    for record in save.slot_data[21]:
        if not isinstance(record, list) or len(record) < 19:
            continue
        try:
            flags = int(record[18] or 0)
            ovr = float(record[9] or 0)
        except (TypeError, ValueError):
            continue
        if flags & staff_type:
            out.append(ovr)
    return out


def _is_redundant(save: SaveGame, person: StaffProfile) -> bool:
    """True if another teammate covers same role with clearly higher OVR."""
    for other in save.get_staff(team_only=True):
        if other.uid == person.uid:
            continue
        shared = other.staff_type & person.staff_type
        if not shared:
            # CFO under strong CEO is partially overlapping on finance
            if person.staff_type & 64 and other.staff_type & 512 and other.overall >= 80:
                if person.overall < 70:
                    return True
            continue
        if other.overall >= person.overall + 10:
            return True
    return False


def _count_better_unemployed(save: SaveGame, person: StaffProfile) -> int:
    count = 0
    threshold = person.overall + 10
    for record in save.slot_data[21]:
        if not isinstance(record, list) or len(record) < 19:
            continue
        try:
            flags = int(record[18] or 0)
            ovr = float(record[9] or 0)
        except (TypeError, ValueError):
            continue
        if not (flags & person.staff_type):
            continue
        if record[6]:
            continue
        if ovr >= threshold:
            count += 1
    return count


def _parse_free_staff_record(record: list) -> Optional[StaffProfile]:
    if not isinstance(record, list) or len(record) < 19:
        return None
    if record[6]:
        return None
    skills: dict[int, float] = {}
    if len(record) > 14 and isinstance(record[14], list) and record[14]:
        block = record[14][0]
        if isinstance(block, dict):
            for key, val in block.items():
                if not isinstance(key, int):
                    continue
                latest = _extract_staff_skill(val)
                if latest is not None and latest > 0:
                    skills[key] = latest
    salary = 0
    if isinstance(record[11], list) and len(record[11]) > 3:
        try:
            salary = int(record[11][3] or 0)
        except (TypeError, ValueError):
            salary = 0
    try:
        ovr = float(record[9] or 0)
        flags = int(record[18] or 0)
    except (TypeError, ValueError):
        return None
    return StaffProfile(
        uid=str(record[0]),
        first_name=str(record[2] or ""),
        last_name=str(record[3] or ""),
        nick=str(record[15] or ""),
        country=str(record[5] or ""),
        team=None,
        overall=ovr,
        staff_type=flags,
        salary=salary,
        skills=skills,
    )


def _extract_staff_skill(val) -> Optional[float]:
    from ..save_loader import _extract_latest_number

    return _extract_latest_number(val)


def recommend_staff_hire(
    save: SaveGame,
    staff_type: int,
    *,
    min_ovr: float = 70.0,
    max_salary: int | None = None,
    prefer_countries: list[str] | None = None,
    limit: int = 4,
) -> list[StaffProfile]:
    """Best free-agent hires for a staff role (CFO=64, Psychologist=8, …).

    Floor: never recommend OVR < 70 for key roles (CFO/psych/coach) — mid 50s
    like Ella Harris must not appear as 'кого брать'.
    """
    # Hard quality floor so we never contradict ourselves after hire
    floor = {
        64: 75.0,  # CFO
        8: 70.0,  # Psychologist
        1: 70.0,  # Coach
        4: 65.0,  # Scout
    }.get(staff_type, 65.0)
    min_ovr = max(min_ovr, floor)
    role_keys = ROLE_SKILL_KEYS.get(staff_type, [])
    prefer = {c.lower() for c in (prefer_countries or []) if c}
    scored: list[tuple[float, StaffProfile]] = []
    for record in save.slot_data[21]:
        cand = _parse_free_staff_record(record)
        if not cand or not (cand.staff_type & staff_type):
            continue
        if cand.overall < min_ovr:
            continue
        ask = cand.salary or max(2000, int(cand.overall * 80))
        if max_salary is not None and ask > max_salary:
            continue
        role_skill = 0.0
        if role_keys:
            vals = [cand.skills[k] for k in role_keys if k in cand.skills]
            role_skill = sum(vals) / len(vals) if vals else 0.0
        rank = cand.overall * 0.7 + role_skill * 2.0
        if prefer and (cand.country or "").lower() in prefer:
            rank += 8.0
        scored.append((rank, cand))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[:limit]]


def format_hire_shortlist(
    candidates: list[StaffProfile],
    *,
    staff_type: int,
    limit: int = 3,
) -> str:
    """One-line actionable shortlist for UI."""
    if not candidates:
        return "На рынке нет подходящих FA — снизьте порог OVR или поднимите бюджет ЗП."
    role_keys = ROLE_SKILL_KEYS.get(staff_type, [])
    bits = []
    for cand in candidates[:limit]:
        ask = cand.salary or max(2000, int(cand.overall * 80))
        top = sorted(
            ((k, v) for k, v in cand.skills.items() if not role_keys or k in role_keys),
            key=lambda x: x[1],
            reverse=True,
        )[:2]
        skill_bit = (
            ", ".join(f"{SKILL_LABELS.get(k, f'#{k}')} {v:.0f}" for k, v in top)
            if top
            else ""
        )
        bits.append(
            f"{cand.display_name} (OVR {cand.overall:.0f}, {cand.country or '?'}, "
            f"ЗП ~{ask:,}"
            + (f", {skill_bit}" if skill_bit else "")
            + ")"
        )
    return " → ".join(bits) if len(bits) == 1 else "; ".join(bits)


def _staff_market_shortlist(
    save: SaveGame, person: StaffProfile, *, limit: int = 4
) -> list[StaffProfile]:
    """Top free agents for the same staff role, OVR clearly above current."""
    return recommend_staff_hire(
        save,
        person.staff_type,
        min_ovr=person.overall + 8,
        limit=limit,
    )


def _format_staff_candidate(cand: StaffProfile, current: StaffProfile) -> str:
    role_keys: list[int] = []
    for bit, keys in ROLE_SKILL_KEYS.items():
        if current.staff_type & bit:
            role_keys = keys
            break
    top = sorted(
        ((k, v) for k, v in cand.skills.items() if not role_keys or k in role_keys),
        key=lambda x: x[1],
        reverse=True,
    )[:4]
    if len(top) < 3:
        top = sorted(cand.skills.items(), key=lambda x: x[1], reverse=True)[:4]
    skill_txt = ", ".join(
        f"{SKILL_LABELS.get(k, f'#{k}')} {v:.0f}" for k, v in top
    ) or "скиллы н/д"
    delta = cand.overall - current.overall
    ask = cand.salary or max(2000, int(cand.overall * 80))
    why = []
    if delta >= 40:
        why.append("огромный апгрейд OVR")
    elif delta >= 20:
        why.append("заметный апгрейд")
    else:
        why.append("чуть сильнее текущего")
    if top and top[0][1] >= 18:
        why.append(f"элитный {SKILL_LABELS.get(top[0][0], '#' + str(top[0][0]))}")
    if cand.country:
        why.append(cand.country)
    return (
        f"{cand.display_name} OVR {cand.overall:.0f} (+{delta:.0f}), "
        f"ориентир ЗП ~{ask:,}; {skill_txt}; {', '.join(why)}"
    )


def _staff_salary(save: SaveGame, uid: str) -> int:
    for record in save.slot_data[21]:
        if not isinstance(record, list) or not record or record[0] != uid:
            continue
        if isinstance(record[11], list) and len(record[11]) > 7:
            hist = record[11][7]
            if isinstance(hist, list) and hist:
                row = hist[0] if isinstance(hist[0], list) else hist
                if isinstance(row, list) and row:
                    try:
                        return int(float(row[-1]))
                    except (TypeError, ValueError):
                        pass
        if isinstance(record[11], list) and len(record[11]) > 3:
            try:
                return int(record[11][3] or 0)
            except (TypeError, ValueError):
                return 0
    return 0


def _staff_contract_end(save: SaveGame, uid: str) -> Optional[datetime]:
    for record in save.slot_data[21]:
        if not isinstance(record, list) or not record or record[0] != uid:
            continue
        if isinstance(record[11], list) and len(record[11]) > 2:
            return SaveGame._ts_to_dt(record[11][2])
    return None
