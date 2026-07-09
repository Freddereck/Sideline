from __future__ import annotations

from ..memory import ingest_market_from_save, recent_moves
from ..models import Recommendation
from ..save_loader import SaveGame, role_name
from .negotiate import format_counter_advice, suggest_counter
from .player_eval import explain_player_score, pick_weakest_roster_player, score_player


def analyze_transfers(save: SaveGame, budget_hint: int | None = None) -> list[Recommendation]:
    roster = save.get_roster()
    offers = save.get_transfer_offers()
    recs: list[Recommendation] = []
    budget = budget_hint if budget_hint is not None else save.budget

    try:
        stats = ingest_market_from_save(save)
        moves = recent_moves(8)
        if moves:
            lines = []
            for m in moves:
                kind = "аренда" if m.get("kind") == "loan" else "трансфер"
                fee = int(m.get("fee") or 0)
                fee_bit = f", fee {fee:,}" if fee else ""
                lines.append(
                    f"{m.get('nick')}: {kind} "
                    f"{m.get('from_team') or '?'} → {m.get('to_team') or '?'}{fee_bit}"
                )
            recs.append(
                Recommendation(
                    priority="low",
                    category="transfer",
                    title=f"Рынок (память): {stats.get('total', len(moves))} переходов",
                    detail=(
                        " · ".join(lines)
                        + " — дайджесты не спамят почту, полная история в market_intel.json"
                    ),
                    meta={"kind": "market_intel", "total": stats.get("total")},
                )
            )
    except Exception:
        pass

    if not roster:
        return [
            Recommendation(
                priority="medium",
                category="transfer",
                title="Состав не найден",
                detail="Не удалось прочитать игроков вашей команды.",
            )
        ]

    weakest = pick_weakest_roster_player(roster, starters_only=True)
    bench = save.get_bench()
    if weakest:
        recs.append(
            Recommendation(
                priority="high",
                category="transfer",
                title=f"Кандидат на замену в основе: {weakest.nick}",
                detail=explain_player_score(weakest, roster),
            )
        )
    if bench:
        best_bench = max(bench, key=lambda p: score_player(p, roster)[0])
        if weakest and score_player(best_bench, roster)[0] > score_player(weakest, roster)[0] + 3:
            recs.append(
                Recommendation(
                    priority="high",
                    category="transfer",
                    title=f"Запас сильнее основы: {best_bench.nick} > {weakest.nick}",
                    detail=(
                        f"Поставьте {best_bench.nick} в стартовый состав. "
                        f"{explain_player_score(best_bench, roster)}"
                    ),
                )
            )

    # Incoming buys of OUR players (we are seller) — include recent inactive bids
    sales = [
        o
        for o in offers
        if o.seller_team == save.team_tag
        and (o.is_active or o.fee > 0)
    ]
    # Prefer active first
    sales.sort(key=lambda o: (o.is_active, o.fee), reverse=True)
    seen_sale_nicks: set[str] = set()
    for offer in sales[:8]:
        if offer.player_nick in seen_sale_nicks:
            continue
        seen_sale_nicks.add(offer.player_nick)
        staff = save.get_staff_by_uid(offer.player_nick)
        if staff:
            from .person_eval import evaluate_staff_member

            verdict = evaluate_staff_member(save, staff)
            sell_ok = verdict.verdict in ("REPLACE", "DELAY", "SELL") or staff.overall < 55
            recs.append(
                Recommendation(
                    priority="high",
                    category="transfer",
                    title=f"Оффер на штат: {staff.display_name} от {offer.buyer_team}",
                    detail=(
                        f"{'ОТПУСКАТЬ' if sell_ok else 'Держать/торг'}. {verdict.as_text()} "
                        f"Fee {offer.fee:,}, их ЗП {offer.salary:,}."
                    ),
                    meta={"direction": "sell_staff", "uid": staff.uid},
                )
            )
            continue
        player = save.get_player_by_nick(offer.player_nick)
        if not player:
            continue
        ask = save.suggest_sell_fee(player, offer.offer_value or offer.fee)
        counter = suggest_counter(
            offer,
            direction="sell",
            fair_fee=ask,
            fair_salary=offer.salary,
        )
        counter_advice = (
            format_counter_advice(counter)
            if counter.get("action") != "ACCEPT"
            else ""
        )
        body_bits = []
        if not offer.player_willing:
            body_bits.append("Игрок/клуб сопротивляется уходу — нужен контр или отказ.")
        if weakest and player.nick == weakest.nick:
            verdict = f"ПРОДАВАТЬ — слабое звено. Цель по цене ≥ {ask:,}"
            priority = "high"
        elif offer.offer_value >= ask or offer.fee >= ask:
            verdict = f"Можно продать — цена адекватна (цель {ask:,})"
            priority = "medium"
        else:
            verdict = f"Контрить до ~{ask:,} или отклонить"
            priority = "medium"
        recs.append(
            Recommendation(
                priority=priority,
                category="transfer",
                title=f"ПРОДАЖА: {offer.player_nick} → {offer.buyer_team}",
                detail=(
                    f"Они предлагают fee {offer.fee:,} / value {offer.offer_value:,}, "
                    f"зарплата {offer.salary:,}. {verdict}. "
                    f"{counter_advice} {' '.join(body_bits)} {explain_player_score(player, roster)}"
                ),
                meta={"direction": "sell", "nick": player.nick, "ask": ask, "counter": counter},
            )
        )

    # Our buy offers (we are buyer)
    active_buys = [
        o for o in offers
        if o.is_active and o.buyer_team == save.team_tag
    ]
    for offer in active_buys[:5]:
        # Staff transfer offers store staff UUID in player_nick
        staff = save.get_staff_by_uid(offer.player_nick)
        if staff:
            from .person_eval import evaluate_staff_member

            verdict = evaluate_staff_member(save, staff)
            we_sell = offer.seller_team == save.team_tag
            title = (
                f"Продажа штата: {staff.display_name}"
                if we_sell
                else f"Покупка штата: {staff.display_name}"
            )
            recs.append(
                Recommendation(
                    priority="high",
                    category="transfer",
                    title=title,
                    detail=(
                        f"{verdict.as_text()} Fee {offer.fee:,}, ЗП {offer.salary:,}, "
                        f"до {offer.expires.strftime('%d.%m.%Y') if offer.expires else '?'}."
                    ),
                    meta={"direction": "staff", "uid": staff.uid},
                )
            )
            continue

        player = save.get_player_by_nick(offer.player_nick)
        if not player:
            continue

        calendar_lock = save.calendar_transfer_lock(player)
        fair = save.suggest_buy_fee(player) or max(3000, int(player.skill * 200))
        chance = save.estimate_transfer_accept_chance(player, offer.fee, offer.salary)
        counter = suggest_counter(
            offer,
            direction="buy",
            fair_fee=fair,
            fair_salary=player.salary,
            seller_pushback=not offer.player_willing,
        )
        counter_advice = (
            format_counter_advice(counter)
            if counter.get("action") != "ACCEPT"
            else ""
        )
        gain = score_player(player, roster, target_role=player.role)[0]
        loss = score_player(weakest, roster)[0] if weakest else 0
        advice = (
            f"Улучшит состав vs {weakest.nick}."
            if weakest and gain > loss + 4
            else "Прирост сомнителен."
        )
        soft = ""
        if calendar_lock and player.transfer_unlock:
            soft = (
                f" Календарный лок до {player.transfer_unlock.strftime('%d.%m.%Y')}, "
                f"но оффер активен — переговоры уже идут."
            )
        price_note = (
            f"Fee {offer.fee:,}, ЗП {offer.salary:,}; справедливая цена ~{fair:,}. "
            f"{'Можно подтверждать.' if offer.fee >= fair * 0.9 else f'Поднимите оффер к {fair:,}.'}"
        )
        recs.append(
            Recommendation(
                priority="high" if gain > loss + 4 else "medium",
                category="transfer",
                title=f"Наша покупка: {player.nick} у {offer.seller_team} (~{chance}%)",
                detail=(
                    f"{advice} {price_note} "
                    f"{counter_advice} "
                    f"{'Клуб/игрок упирается — нужен контр.' if not offer.player_willing else ''} "
                    f"{explain_player_score(player, roster)}{soft}"
                ),
                meta={"direction": "buy", "chance": chance, "fair_fee": fair, "counter": counter},
            )
        )

    spend = save.transfer_spend_budget()
    recs.append(
        Recommendation(
            priority="high" if spend["mode"] in ("freeze", "careful") else "low",
            category="transfer",
            title=f"Лимит покупок: {spend['available']:,} (режим {spend['mode']})",
            detail=(
                f"Касса {spend['cash']:,}, резерв ФОТ {spend['reserve']:,}, "
                f"runway ~{spend['runway_months']} мес. "
                "Смотрите вкладку «Скаутинг» — цели с привязкой «вместо кого»."
            ),
            meta={"kind": "budget_gate", **spend},
        )
    )

    live_listings = save.get_transfer_listings(min_skill=75, limit=60)
    cap = int(spend["available"] or 0)
    if live_listings and weakest and spend["mode"] != "freeze" and cap > 0:
        picked = []
        for listing in live_listings:
            player = save.get_player_by_nick(listing.nick)
            if not player or player.transfer_locked or save.calendar_transfer_lock(player):
                continue
            if listing.price > cap:
                continue
            gain = score_player(player, roster, target_role=weakest.role)[0]
            loss = score_player(weakest, roster)[0]
            if gain <= loss + 4:
                continue
            picked.append((gain - loss, player, listing))

        picked.sort(key=lambda x: x[0], reverse=True)
        for delta, player, listing in picked[:3]:
            fair = save.suggest_buy_fee(player)
            chance = save.estimate_transfer_accept_chance(
                player, listing.price or fair, listing.salary or player.salary
            )
            recs.append(
                Recommendation(
                    priority="high",
                    category="transfer",
                    title=f"Купить: {player.nick} → вместо {weakest.nick} · ~{chance}%",
                    detail=(
                        f"Улучшение +{delta:.1f} vs {weakest.nick}. "
                        f"Свободный агент, fee ~{listing.price:,}, цель ~{fair:,}. "
                        f"{explain_player_score(player, roster, target_role=weakest.role)}."
                    ),
                    meta={"nick": player.nick, "replaces": weakest.nick, "chance": chance},
                )
            )

    if len(recs) <= 1:
        recs.append(
            Recommendation(
                priority="low",
                category="transfer",
                title="Подходящих сделок на рынке мало",
                detail="Дождитесь отчёта скаута или нового трансферного окна.",
            )
        )
    return recs
