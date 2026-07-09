from __future__ import annotations

from ..models import Recommendation
from ..save_loader import SaveGame
from .person_eval import evaluate_all_people, evaluate_staff_member


def analyze_staff(save: SaveGame) -> list[Recommendation]:
    staff = save.get_staff(team_only=True)
    active = [o for o in save.get_contract_offers() if o.is_active]

    if not staff:
        return [
            Recommendation(
                priority="medium",
                category="staff",
                title="Штат не найден",
                detail="В сейве нет сотрудников с тегом вашей команды.",
            )
        ]

    recs: list[Recommendation] = [
        Recommendation(
            priority="low",
            category="staff",
            title=f"Штат: {len(staff)} человек — полный разбор",
            detail="По каждому: вердикт KEEP/REPLACE/DELAY/RENEGOTIATE, сравнение с рынком и дублями ролей.",
            meta={"kind": "summary"},
        )
    ]

    for person in sorted(staff, key=lambda s: s.overall, reverse=True):
        # Pure CEO avatar = player manager — skip noisy staff cards
        if person.staff_type & 512 and not (person.staff_type & ~512):
            continue
        verdict = evaluate_staff_member(save, person)
        recs.append(
            Recommendation(
                priority=verdict.priority,
                category="staff",
                title=f"{verdict.name} · {verdict.role} · {verdict.verdict}",
                detail=verdict.as_text(),
                meta={
                    "kind": "staff",
                    "uid": person.uid,
                    "name": verdict.name,
                    "role": verdict.role,
                    "overall": person.overall,
                    "verdict": verdict.verdict,
                    "score": verdict.score,
                    **verdict.meta,
                },
            )
        )

    for offer in active:
        person = save.get_staff_by_uid(offer.person_key) or save.get_staff_by_name(offer.person_key)
        if person is None:
            player = save.get_player_by_nick(offer.person_key)
            if player:
                from .person_eval import evaluate_player

                v = evaluate_player(save, player)
                recs.append(
                    Recommendation(
                        priority="high",
                        category="staff",
                        title=f"Контракт игрока: {player.nick} → {v.verdict}",
                        detail=(
                            f"{v.as_text()} Оффер: {offer.salary:,} / {offer.months} мес."
                        ),
                        meta={"kind": "contract", "person": player.nick, "verdict": v.verdict},
                    )
                )
            continue

        v = evaluate_staff_member(save, person)
        recs.append(
            Recommendation(
                priority="high",
                category="staff",
                title=f"Продление: {person.display_name} → {v.verdict}",
                detail=(
                    f"{v.as_text()} Оффер на столе: {offer.salary:,} / {offer.months} мес."
                ),
                meta={
                    "kind": "contract",
                    "person": person.display_name,
                    "verdict": v.verdict,
                    "salary": offer.salary,
                },
            )
        )

    return recs


def analyze_all_people_section(save: SaveGame) -> list[Recommendation]:
    """Optional combined people audit for overview."""
    people = evaluate_all_people(save)
    recs: list[Recommendation] = []
    hot = [
        p
        for p in people
        if p.verdict in ("REPLACE", "SELL", "RENEGOTIATE", "TRAIN")
        or (p.verdict == "DELAY" and not p.meta.get("locked"))
    ]
    for person in hot[:8]:
        recs.append(
            Recommendation(
                priority=person.priority,
                category="overview",
                title=f"{person.name} ({person.role}) → {person.verdict}",
                detail=person.as_text(),
                meta={"verdict": person.verdict, "kind": person.kind},
            )
        )
    return recs
