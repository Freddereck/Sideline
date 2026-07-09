from __future__ import annotations

# StaffRole bit flags from game metadata (StaffRole enum order):
# Coach, Physiotherapist, Scout, Psychologist, Analyst,
# PrManager, CFO, Lawyer, EventManager, CEO
STAFF_TYPE_NAMES = {
    1: "Тренер",
    2: "Физиотерапевт",
    4: "Скаут",
    8: "Психолог",
    16: "Аналитик",
    32: "PR-менеджер",
    64: "Финансовый директор",
    128: "Юрист",
    256: "Ивент-менеджер",
    512: "CEO",
}

STAFF_FOCUS = {
    1: "тренировки и развитие игроков",
    2: "восстановление / травмы",
    4: "качество скаут-отчётов и поиск игроков",
    8: "мораль / менталка состава",
    16: "разбор соперников и мета",
    32: "бренд, соцсети, публичный имидж",
    64: "бюджет, зарплаты, операционные расходы",
    128: "контракты, суды, скорость переговоров",
    256: "ивенты, активность, комьюнити",
    512: "стратегия клуба, спонсоры, лидерство организации",
}


def staff_role_name(type_flags: int) -> str:
    names = [name for bit, name in STAFF_TYPE_NAMES.items() if type_flags & bit]
    return ", ".join(names) if names else f"Штат #{type_flags}"


def staff_impact_summary(type_flags: int, overall: float, skills: dict[int, float]) -> str:
    role = staff_role_name(type_flags)
    top = sorted(skills.items(), key=lambda x: x[1], reverse=True)[:3]
    top_txt = ", ".join(f"{k}:{v:.0f}" for k, v in top) if top else "нет скиллов"
    focus = "общий вклад в организацию"
    for bit, text in STAFF_FOCUS.items():
        if type_flags & bit:
            focus = text
            break
    return f"{role} (overall {overall:.0f}) — {focus}. Топ-скиллы: {top_txt}"
