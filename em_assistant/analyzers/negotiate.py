from __future__ import annotations

from typing import Literal

from ..models import TransferOffer

Direction = Literal["buy", "sell"]
Action = Literal["ACCEPT", "COUNTER", "WALK"]


def _money(value: int | float | None) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def suggest_counter(
    offer: TransferOffer,
    *,
    direction: Direction,
    fair_fee: int,
    fair_salary: int = 0,
    deal_ready: bool = False,
    seller_pushback: bool | None = None,
) -> dict[str, int | str]:
    """Единая эвристика следующего шага в трансферных переговорах."""
    round_no = _money(offer.negotiation_round)
    fee_now = _money(offer.fee)
    value_now = _money(offer.offer_value)
    current_fee = max(fee_now, value_now) if direction == "sell" else fee_now
    current_salary = _money(offer.salary)
    counter_fee = _money(offer.counter_fee)
    counter_salary = _money(offer.counter_salary)
    fair_fee = _money(fair_fee)
    fair_salary = _money(fair_salary)
    salary_target = counter_salary or fair_salary or current_salary

    if deal_ready:
        return {
            "fee": current_fee or counter_fee or fair_fee,
            "salary": current_salary or salary_target,
            "action": "ACCEPT",
            "reason": "контрагент готов закрывать сделку",
            "round": round_no,
        }

    if direction == "sell":
        ask = max(fair_fee, counter_fee)
        if round_no >= 3 and ask and current_fee < ask * 0.75:
            return {
                "fee": ask,
                "salary": salary_target,
                "action": "WALK",
                "reason": "после 3 раундов оффер далёк от цели продажи",
                "round": round_no,
            }
        if ask and current_fee < ask * 0.9:
            return {
                "fee": ask,
                "salary": salary_target,
                "action": "COUNTER",
                "reason": "оффер ниже цели продажи",
                "round": round_no,
            }
        return {
            "fee": current_fee or ask,
            "salary": salary_target,
            "action": "ACCEPT",
            "reason": "цена близко к цели продажи",
            "round": round_no,
        }

    pushback = (
        bool(seller_pushback)
        if seller_pushback is not None
        else (not offer.player_willing or counter_fee > 0 or counter_salary > 0)
    )
    fee_target = current_fee or fair_fee
    if pushback and round_no <= 1:
        fee_target = max(fair_fee, int(current_fee * 1.1), counter_fee)
    elif pushback or (fair_fee and current_fee < fair_fee * 0.9):
        fee_target = max(fair_fee, int(current_fee * 1.08), counter_fee)

    salary_ok = not fair_salary or current_salary >= fair_salary * 0.9
    fee_ok = not fair_fee or current_fee >= fair_fee * 0.9
    requested_too_high = (
        (bool(fair_fee) and counter_fee > fair_fee * 1.45)
        or (bool(fair_salary) and counter_salary > fair_salary * 1.4)
    )
    if round_no >= 3 and ((fair_fee and current_fee < fair_fee * 0.8) or requested_too_high):
        return {
            "fee": fee_target,
            "salary": salary_target,
            "action": "WALK",
            "reason": "после 3 раундов условия далеко от справедливых",
            "round": round_no,
        }
    if pushback or not fee_ok or not salary_ok:
        return {
            "fee": fee_target,
            "salary": salary_target,
            "action": "COUNTER",
            "reason": "нужен следующий контр по условиям",
            "round": round_no,
        }
    return {
        "fee": current_fee or fair_fee,
        "salary": current_salary or salary_target,
        "action": "ACCEPT",
        "reason": "условия близко к цели",
        "round": round_no,
    }


def format_counter_advice(suggestion: dict[str, int | str]) -> str:
    round_no = int(suggestion.get("round") or 0)
    action = str(suggestion.get("action") or "")
    fee = int(suggestion.get("fee") or 0)
    salary = int(suggestion.get("salary") or 0)
    if action == "COUNTER":
        terms = f"fee {fee:,}"
        if salary:
            terms += f" / ЗП {salary:,}"
        return f"Раунд {round_no} — контр {terms}, иначе отказ."
    if action == "WALK":
        return f"Раунд {round_no} — условия далеко от цели, лучше отказ."
    return f"Раунд {round_no} — условия близко к цели, можно принимать."
