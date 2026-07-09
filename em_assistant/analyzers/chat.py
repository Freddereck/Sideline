from __future__ import annotations

from ..models import DialogueMessage, Recommendation
from ..save_loader import SaveGame
from .person_eval import choice_for_verdict, evaluate_person


def analyze_dialogues(save: SaveGame) -> list[Recommendation]:
    pending = save.get_pending_dialogues()
    if not pending:
        return [
            Recommendation(
                priority="low",
                category="chat",
                title="Нет ожидающих разговоров",
                detail=(
                    "Социальный чат чист: все «Разговор» закрыты или уже отвечены. "
                    "Новый диалог появится здесь автоматически."
                ),
                meta={"kind": "summary", "count": 0, "cleared": True},
            )
        ]

    recs: list[Recommendation] = [
        Recommendation(
            priority="high",
            category="chat",
            title=f"Разговоры ждут ответа: {len(pending)}",
            detail=(
                "Социальный чат. По каждому человеку — полный вердикт: "
                "держать / заменить / отложить / продлить, и какой ответ выбрать. "
                "После ответа в игре нажми «Ответил» в оверлее — сейв часто "
                "обновляет флаг с задержкой."
            ),
            meta={"kind": "summary", "count": len(pending)},
        )
    ]
    for msg in pending:
        recs.extend(_analyze_one(save, msg))
    return recs


def _analyze_one(save: SaveGame, msg: DialogueMessage) -> list[Recommendation]:
    date_str = msg.date.strftime("%d.%m.%Y") if msg.date else "?"
    kind = "игрок" if msg.person_kind == 1 else "штат"
    choices = [c.text for c in msg.choices]
    choice_block = " | ".join(f"«{t}»" for t in choices[:3]) if choices else "—"

    verdict = evaluate_person(save, msg.person_key)
    pick = choice_for_verdict(verdict.verdict if verdict else "DELAY", msg.choices)

    recs: list[Recommendation] = [
        Recommendation(
            priority="high",
            category="chat",
            title=f"Разговор: {msg.person_name} · {msg.topic_name}",
            detail=(
                f"{date_str}, {kind}. Спрашивает: «{msg.text}» "
                f"Варианты: {choice_block}."
            ),
            meta={
                "kind": "dialogue",
                "person": msg.person_name,
                "person_key": msg.person_key,
                "scenario_id": msg.scenario_id,
                "topic": msg.topic_name,
                "choices": choices,
                "suggested_choice": pick,
            },
        )
    ]

    if verdict:
        role_line = f"{verdict.role}, OVR/оценка {verdict.overall or verdict.score:.0f}"
        recs.append(
            Recommendation(
                priority=verdict.priority,
                category="chat",
                title=f"Анализ: {verdict.name} ({verdict.role}) → {verdict.verdict}",
                detail=(
                    f"{verdict.as_text()} "
                    f"Профиль: {role_line}. "
                    f"Ответ в чате: {pick}."
                ),
                meta={
                    "kind": "person_verdict",
                    "person": verdict.name,
                    "role": verdict.role,
                    "verdict": verdict.verdict,
                    "score": verdict.score,
                    "choice": pick,
                    **verdict.meta,
                },
            )
        )
    else:
        recs.append(
            Recommendation(
                priority="medium",
                category="chat",
                title=f"Нет профиля: {msg.person_name}",
                detail=f"Человек не найден в штате/составе. Нейтральный ответ: {pick}.",
            )
        )

    topic_extra = _topic_context(save, msg, verdict)
    if topic_extra:
        recs.append(
            Recommendation(
                priority="medium",
                category="chat",
                title=f"Контекст темы: {msg.topic_name}",
                detail=topic_extra,
            )
        )
    return recs


def _topic_context(save: SaveGame, msg: DialogueMessage, verdict) -> str:
    text = msg.text.lower()
    topic = msg.topic
    if topic == 9 or "контракт" in text:
        if not verdict:
            return ""
        if verdict.verdict in ("REPLACE", "SELL", "DELAY"):
            return (
                "Это просьба улучшить условия. По анализу апгрейд невыгоден — "
                "не обещайте повышение, максимум «обсудим позже»."
            )
        if verdict.verdict == "RENEGOTIATE":
            return (
                "Контракт на исходе и человек полезен — входите в переговоры, "
                "но держите ЗП в рамках рынка."
            )
        return "Можно обсуждать, если сумма адекватна вкладу."

    if topic in (20, 21) or "болен" in text or "травм" in text:
        return "Приоритет — здоровье. Подтвердите отдых, проверьте физио, уберите из основы."

    if topic in (0, 1) or "спонсор" in text:
        snap = save.get_budget_snapshot()
        return (
            f"Баланс {snap.cash:,}, ФОТ ~{snap.monthly_salaries:,}/мес, "
            f"этот месяц +{snap.month_income:,}/−{snap.month_expense:,}. "
            f"{'Спонсоры срочно нужны.' if snap.cash < snap.monthly_salaries * 3 else 'Спонсоры полезны, без паники.'}"
        )

    if "социальн" in text or "контент" in text:
        return "Тема медиа/PR — смотрите силу PR-менеджера в штате."

    return ""
