from __future__ import annotations

from ..models import DialogueMessage, MapPlayerStats, Recommendation
from ..save_loader import SaveGame
from .person_eval import choice_for_verdict, evaluate_person
from .player_eval import explain_player_score, score_player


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
    # Playtime / bench topics need stats-driven choice, not generic SELL→loan
    playtime = _is_playtime_topic(msg)
    if playtime and msg.person_kind == 1:
        pick, play_detail, play_meta = _playtime_advice(save, msg, verdict, choices)
    else:
        pick = choice_for_verdict(verdict.verdict if verdict else "DELAY", msg.choices)
        play_detail = ""
        play_meta = {}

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

    if play_detail:
        recs.append(
            Recommendation(
                priority="high",
                category="chat",
                title=f"Игровое время: {msg.person_name}",
                detail=play_detail,
                meta={"kind": "playtime", "choice": pick, **play_meta},
            )
        )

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
    if topic_extra and not play_detail:
        recs.append(
            Recommendation(
                priority="medium",
                category="chat",
                title=f"Контекст темы: {msg.topic_name}",
                detail=topic_extra,
            )
        )
    return recs


def _is_playtime_topic(msg: DialogueMessage) -> bool:
    if msg.topic == 24:
        return True
    text = (msg.text or "").lower()
    return any(
        k in text
        for k in (
            "скамейк",
            "игровое время",
            "не сыграл",
            "не сыграла",
            "стартов",
            "запас",
            "бенч",
        )
    )


def _pick_choice(choices: list[str], *needles: str, fallback_idx: int = 0) -> str:
    if not choices:
        return "выберите в игре"
    low = [c.lower() for c in choices]
    for i, t in enumerate(low):
        if any(n in t for n in needles):
            return f"«{choices[i]}»"
    idx = min(fallback_idx, len(choices) - 1)
    return f"«{choices[idx]}»"


def _recent_player_maps(save: SaveGame, nick: str, limit: int = 8) -> list[MapPlayerStats]:
    rows: list[MapPlayerStats] = []
    for m in reversed(save.iter_map_results()):
        for p in m.players or []:
            if p.nick.lower() == nick.lower():
                rows.append(p)
                break
        if len(rows) >= limit:
            break
    return list(reversed(rows))


def _playtime_advice(
    save: SaveGame,
    msg: DialogueMessage,
    verdict,
    choices: list[str],
) -> tuple[str, str, dict]:
    """Should this bench player get starter minutes? Stats + roster comparison."""
    player = save.get_player_by_nick(msg.person_key) or save.get_player_by_nick(
        msg.person_name
    )
    if not player:
        pick = _pick_choice(choices, "потерп", "время", "аренд", fallback_idx=1)
        return pick, "Профиль не найден — нейтральный ответ.", {}

    roster = save.get_roster()
    starters = [p for p in roster if p.is_starter] or roster
    score, _ = score_player(player, roster)
    starter_scores = sorted(
        ((score_player(p, roster)[0], p) for p in starters),
        key=lambda x: x[0],
    )
    weak_score, weak = starter_scores[0] if starter_scores else (score, player)
    avg_start = (
        sum(s for s, _ in starter_scores) / len(starter_scores) if starter_scores else score
    )

    maps = _recent_player_maps(save, player.nick, 10)
    if maps:
        avg_adr = sum(p.adr for p in maps) / len(maps)
        kd = sum(p.kills for p in maps) / max(1, sum(p.deaths for p in maps))
        maps_n = len(maps)
        form_bit = f"в {maps_n} недавних картах ср. ADR {avg_adr:.0f}, K/D {kd:.2f}"
    else:
        avg_adr = 0.0
        kd = 0.0
        maps_n = 0
        form_bit = "в MapStats нет его строк — давно не в заявке / нет данных"

    delta = score - weak_score
    # Decision: SELL/REPLACE → don't promise starter on thin evidence
    toxic_or_sell = bool(verdict and verdict.verdict in ("SELL", "REPLACE"))
    solid_form = maps_n >= 2 and avg_adr >= 75 and kd >= 0.95
    clear_upgrade = delta >= 8 or (delta >= 3 and solid_form and score >= avg_start - 2)

    promote = (not toxic_or_sell and (delta >= 3 or (solid_form and score >= avg_start - 3))) or (
        toxic_or_sell and clear_upgrade and solid_form
    )
    loan = (not promote) and (
        toxic_or_sell
        or score + 5 < avg_start
        or player.morale < 40
        or (maps_n >= 1 and kd < 0.85 and avg_adr < 80)
    )
    wait = not promote and not loan

    if promote:
        pick = _pick_choice(
            choices,
            "стартов",
            "основ",
            "обещаю",
            "с этого момента",
            fallback_idx=0,
        )
        action = (
            f"СТОИТ ВЫХОД В ОСНОВУ вместо {weak.nick} "
            f"(оценка {score:.0f} vs {weak_score:.0f}, Δ{delta:+.0f})."
        )
    elif loan:
        pick = _pick_choice(choices, "аренд", "рассмотр", fallback_idx=1)
        action = (
            f"В основу не тянет (оценка {score:.0f}, ср. основы {avg_start:.0f}). "
            f"Аренда/продажа лучше пустых обещаний."
        )
    else:
        pick = _pick_choice(choices, "потерп", "время придёт", "подожд", fallback_idx=2)
        action = (
            f"Пока ждать: близко к запасу основы (оценка {score:.0f}, слабый старт "
            f"{weak.nick} {weak_score:.0f}), но без явного апгрейда."
        )

    detail = (
        f"{action} Слот: {'запас' if player.is_bench or not player.is_starter else 'основа'}; "
        f"форма {player.skill:.0f}, {player.role_label}; {form_bit}. "
        f"{explain_player_score(player, roster, short=True)} "
        f"Ответ: {pick}."
    )
    meta = {
        "promote": promote,
        "loan": loan,
        "wait": wait,
        "score": score,
        "weak_starter": weak.nick,
        "weak_score": weak_score,
        "maps": maps_n,
        "avg_adr": round(avg_adr, 1),
        "kd": round(kd, 2),
    }
    return pick, detail, meta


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
