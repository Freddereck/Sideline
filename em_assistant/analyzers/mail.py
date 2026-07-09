from __future__ import annotations

import re

from ..memory import ingest_market_from_save, recent_moves
from ..models import Recommendation
from ..save_loader import SaveGame, role_name
from ..staff_types import staff_impact_summary
from .negotiate import format_counter_advice, suggest_counter
from .player_eval import explain_player_score, pick_weakest_roster_player, score_player
from .tournament import build_tournament_prep


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "")


def _extract_staff_uid(text: str) -> str | None:
    m = re.search(r"staff:([0-9a-fA-F\-]{36})", text or "")
    return m.group(1) if m else None


def _extract_buyer_from_body(body: str) -> str | None:
    """Signature after 'С уважением,' often has the buying org name."""
    clean = _strip_tags(body or "")
    m = re.search(
        r"с\s+уважением\s*[,.]?\s*\r?\n\s*([^\r\n<]{2,60})",
        clean,
        re.I,
    )
    if m:
        name = m.group(1).strip(" .")
        if name and name.lower() not in ("уважением", "rpit", "команда"):
            return name
    return None


def _person_label_from_mail(save: SaveGame, email) -> str:
    """Resolve empty <link> display names from staff:/player: tags."""
    raw = email.subject or ""
    staff_uid = _extract_staff_uid(raw + " " + (email.body or ""))
    if staff_uid:
        st = save.get_staff_by_uid(staff_uid)
        if st:
            return st.display_name
    m = re.search(r'player:([^"<>]+)', raw, re.I)
    if m:
        return m.group(1).strip()
    stripped = _strip_tags(raw)
    m2 = re.search(r"трансферу\s*[–\-—]\s*(.+)$", stripped, re.I)
    if m2 and m2.group(1).strip():
        return m2.group(1).strip()
    return "?"


def _body_deal_ready(body: str) -> bool:
    low = (body or "").lower()
    keys = (
        "полностью довольны",
        "финализир",
        "никаких вопросов",
        "давайте финализ",
        "готовы заключить",
        "принимаем условия",
        "согласны с предложением",
    )
    return any(k in low for k in keys)


def analyze_mail(save: SaveGame) -> list[Recommendation]:
    recs: list[Recommendation] = []
    roster = save.get_roster()
    emails = save.get_emails()
    # Newest first so transfer threads keep the latest stance
    emails = sorted(
        emails,
        key=lambda e: e.date.timestamp() if e.date else 0,
        reverse=True,
    )
    offers = {o.email_uuid: o for o in save.get_transfer_offers() if o.email_uuid}
    offers_by_person = {}
    for o in save.get_transfer_offers():
        offers_by_person[o.player_nick] = o
        if o.email_uuid:
            offers[o.email_uuid] = o
    contracts = {o.email_uuid: o for o in save.get_contract_offers() if o.email_uuid}
    seen_transfer_keys: set[str] = set()

    # Persist market intel from digests / SlotData[5] before per-mail analysis
    try:
        ingest_market_from_save(save)
    except Exception:
        pass

    for email in emails:
        subj = _strip_tags(email.subject).lower()
        body = _strip_tags(email.body).lower()
        if "отчёт скаута" in subj or "отчет скаута" in subj:
            recs.extend(_analyze_scout_email(save, email, roster))
        elif "переговоры по трансферу" in subj:
            staff_uid = _extract_staff_uid(email.subject + " " + email.body)
            player_match = re.search(r'player:([^"<>]+)', email.subject, re.I)
            tkey = staff_uid or (player_match.group(1) if player_match else None)
            if not tkey:
                # fallback: stripped subject nick
                m = re.search(r"трансферу\s*[–\-—]\s*(\S+)", _strip_tags(email.subject), re.I)
                tkey = m.group(1) if m else _strip_tags(email.subject)[:40]
            if tkey in seen_transfer_keys:
                continue
            seen_transfer_keys.add(tkey)

            if staff_uid:
                recs.extend(
                    _analyze_staff_transfer_email(
                        save, email, offers, offers_by_person, staff_uid
                    )
                )
            elif email.attach_type == 4:
                recs.extend(_analyze_our_buy_email(save, email, offers, roster))
            elif email.attach_type == 0:
                recs.extend(_analyze_sale_of_our_player_email(save, email, offers, roster))
            else:
                recs.extend(_analyze_transfer_by_tags(save, email, offers, roster))
        elif "переговоры по контракту" in subj:
            recs.extend(_analyze_contract_email(save, email, contracts))
        elif _is_transfer_news(subj, body) or email.attach_type == 5:
            if email.attach_type == 5 or "сегодняшние трансфер" in subj:
                # Persist to market_intel only — do not spam mail/chat UI
                continue
            recs.extend(_analyze_transfer_news(save, email, roster))
        elif _is_tournament_mail(subj, body):
            recs.extend(_analyze_tournament_mail(save, email))
        elif "бюджет" in subj or "бюджет" in body:
            recs.append(
                Recommendation(
                    priority="high",
                    category="budget",
                    title=_strip_tags(email.subject)[:100],
                    detail=_strip_tags(email.body)[:240].replace("\r", " ").strip(),
                )
            )

    return _dedupe(recs) if recs else [
        Recommendation(
            priority="low",
            category="mail",
            title="Нет писем для анализа",
            detail="Нет скаут-отчётов, трансферов, контрактов или новостей рынка.",
        )
    ]


def _is_tournament_mail(subj: str, body: str) -> bool:
    text = f"{subj}\n{body}"
    keys = (
        "турнир",
        "квалификац",
        "приглашен",
        "регистрац",
        "challenger",
        "grid",
    )
    return any(k in text for k in keys)


def _is_transfer_news(subj: str, body: str) -> bool:
    text = f"{subj}\n{body}".lower()
    keys = (
        "выставлен на трансфер",
        "доступен после",
        "открытый рынок",
        "обновление рынка",
        "срочно:",
        "@dust2",
        "dust2",
        "сегодняшние трансферы",
    )
    return any(k in text for k in keys)


def _dedupe(recs: list[Recommendation]) -> list[Recommendation]:
    seen: set[tuple[str, str]] = set()
    out: list[Recommendation] = []
    for rec in recs:
        nick = ""
        if isinstance(rec.meta, dict):
            nick = str(rec.meta.get("nick") or rec.meta.get("uid") or "")
        key = (rec.category, nick or rec.title)
        if key in seen:
            continue
        seen.add(key)
        out.append(rec)
    return out


def _extract_player_from_news(subject: str, body: str) -> tuple[str | None, str | None, str | None]:
    """Return (nick, team, role_hint)."""
    clean_subj = _strip_tags(subject)
    clean_body = _strip_tags(body)

    nick = None
    team = None
    role = None

    m = re.search(
        r"(?:СРОЧНО:\s*)?([A-Za-z0-9_\-\.]+)\s+выставлен на трансфер в\s+(.+)",
        clean_subj,
        re.I,
    )
    if m:
        nick, team = m.group(1).strip(), m.group(2).strip()

    if not nick:
        m = re.search(
            r"Обновление рынка:\s*([A-Za-z0-9_\-\.]+)\s+доступен",
            clean_subj,
            re.I,
        )
        if m:
            nick = m.group(1).strip()

    if not nick:
        m = re.search(
            r"выставили\s+([A-Za-z0-9_\-\.]+)\s+на",
            clean_body,
            re.I,
        )
        if m:
            nick = m.group(1).strip()

    if not team:
        m = re.search(r"когда\s+([A-Za-z0-9_\-\. ]+?)\s+выставили", clean_body, re.I)
        if m:
            team = m.group(1).strip()

    m = re.search(r"своего\s+(AWP|Entry|Rifler|Support|IGL|Lurker)", clean_body, re.I)
    if m:
        role = m.group(1)

    return nick, team, role


def _format_move_line(move: dict) -> str:
    nick = move.get("nick") or "?"
    kind = "аренда" if move.get("kind") == "loan" else "трансфер"
    fr = move.get("from_team") or "?"
    to = move.get("to_team") or "?"
    fee = int(move.get("fee") or 0)
    sal = int(move.get("salary") or 0)
    pl = move.get("player") or {}
    ovr = pl.get("overall")
    role = pl.get("role") or ""
    bits = [f"{nick}: {kind} {fr} → {to}"]
    if fee:
        bits.append(f"fee {fee:,}")
    if sal:
        bits.append(f"ЗП {sal:,}")
    if ovr:
        bits.append(f"OVR {ovr}")
    if role:
        bits.append(str(role))
    until = move.get("until")
    if until:
        bits.append(f"до {until}")
    return "; ".join(bits)


def _analyze_transfer_digest(save: SaveGame, email, roster: list) -> list[Recommendation]:
    """Daily CS2News / Dust2 digest → structured market intel summary."""
    date_str = email.date.strftime("%d.%m.%Y") if email.date else "?"
    # Prefer moves tied to this email's UUIDs; else recent body-parsed
    uid_set = set(email.offer_uuids or [])
    moves = []
    for m in recent_moves(80):
        mid = str(m.get("id") or "")
        if uid_set and mid.startswith("deal:") and mid[5:] in uid_set:
            moves.append(m)
        elif not uid_set and m.get("email_date") and email.date:
            if str(m.get("email_date"))[:10] == email.date.strftime("%Y-%m-%d"):
                moves.append(m)
    if not moves:
        # Fallback: parse body only for this email display
        from ..memory import _parse_loan_lines, _player_snapshot

        for loan in _parse_loan_lines(email.body or ""):
            moves.append(
                {
                    **loan,
                    "fee": 0,
                    "salary": 0,
                    "player": _player_snapshot(save, loan["nick"]),
                }
            )

    if not moves:
        return [
            Recommendation(
                priority="low",
                category="mail",
                title=f"Дайджест рынка {date_str}",
                detail=(
                    "Письмо без конкретных переходов в тексте — "
                    "структурные сделки из вложения уже в базе intel."
                ),
                meta={"kind": "digest", "count": 0},
            )
        ]

    lines = [_format_move_line(m) for m in moves[:12]]
    more = len(moves) - len(lines)
    detail = " · ".join(lines)
    if more > 0:
        detail += f" · …ещё {more}"

    # Flag anyone who beats our weakest starter
    weakest = pick_weakest_roster_player(roster, starters_only=True)
    tips: list[str] = []
    if weakest:
        weak_score = score_player(weakest, roster)[0]
        for m in moves:
            nick = m.get("nick")
            if not nick:
                continue
            p = save.get_player_by_nick(nick)
            if not p or p.transfer_locked:
                continue
            total, _ = score_player(p, roster, target_role=p.role)
            if total > weak_score + 4:
                tips.append(
                    f"{p.nick} (OVR {p.overall:.0f}) сильнее {weakest.nick} — смотреть"
                )
    if tips:
        detail += " | Внимание: " + "; ".join(tips[:3])

    return [
        Recommendation(
            priority="medium" if tips else "low",
            category="mail",
            title=f"Дайджест рынка {date_str}: {len(moves)} переход(ов)",
            detail=detail,
            meta={
                "kind": "digest",
                "count": len(moves),
                "nicks": [m.get("nick") for m in moves if m.get("nick")],
            },
        )
    ]


def _analyze_transfer_news(save: SaveGame, email, roster: list) -> list[Recommendation]:
    nick, team, role_hint = _extract_player_from_news(email.subject, email.body)
    if not nick:
        return [
            Recommendation(
                priority="low",
                category="mail",
                title="Новость рынка (без ника)",
                detail=_strip_tags(email.subject)[:120],
            )
        ]

    player = save.get_player_by_nick(nick)
    weakest = pick_weakest_roster_player(roster, starters_only=True)
    if not player:
        return [
            Recommendation(
                priority="medium",
                category="mail",
                title=f"На рынке: {nick}" + (f" ({team})" if team else ""),
                detail=f"Игрок упомянут в почте, но не найден в базе сейва. Роль: {role_hint or '?'}.",
                meta={"nick": nick, "team": team},
            )
        ]

    if player.transfer_locked or save.calendar_transfer_lock(player):
        unlock = (
            player.transfer_unlock.strftime("%d.%m.%Y")
            if player.transfer_unlock
            else "?"
        )
        return [
            Recommendation(
                priority="low",
                category="mail",
                title=f"На рынке: {player.nick} — лок до {unlock}",
                detail=(
                    f"Игрок недавно в клубе, переговоры недоступны до {unlock}. "
                    f"В шортлист, не в офферы. "
                    f"{explain_player_score(player, roster, target_role=player.role)}"
                ),
                meta={"nick": player.nick, "locked": True, "unlock": unlock},
            )
        ]

    total, _ = score_player(player, roster, target_role=player.role)
    weak_total = score_player(weakest, roster)[0] if weakest else 0
    chance = save.estimate_transfer_accept_chance(player)
    fair = save.suggest_buy_fee(player)
    useful = total > weak_total + 4

    return [
        Recommendation(
            priority="high" if useful else "medium",
            category="mail",
            title=f"Трансфер-новость: {player.nick}",
            detail=(
                f"{'НУЖЕН' if useful else 'Скорее не нужен'}. "
                f"{explain_player_score(player, roster, target_role=player.role)}. "
                f"Команда {team or player.team or '?'}. "
                f"Цель по цене ~{fair:,}, шанс ~{chance}%. "
                f"{'Может заменить ' + weakest.nick if useful and weakest else 'Не лучше текущего слабого звена'}."
            ),
            meta={
                "nick": player.nick,
                "useful": useful,
                "chance": chance,
                "score": round(total, 1),
            },
        )
    ]


def _analyze_contract_email(save: SaveGame, email, contracts: dict) -> list[Recommendation]:
    recs: list[Recommendation] = []
    name_match = re.search(r"контракту\s*[–\-—]\s*(.+)$", _strip_tags(email.subject), re.I)
    person_name = name_match.group(1).strip() if name_match else "?"

    offer = None
    for uid in email.offer_uuids:
        if uid in contracts:
            offer = contracts[uid]
            break

    staff = save.get_staff_by_name(person_name)
    if staff is None and offer:
        staff = save.get_staff_by_uid(offer.person_key)

    body = _strip_tags(email.body).lower()
    agreed = "согласи" in body or "подтвердить" in body

    if staff:
        keep = staff.overall >= 55
        impact = staff_impact_summary(staff.staff_type, staff.overall, staff.skills)
        salary = offer.salary if offer else 0
        months = offer.months if offer else 0
        recs.append(
            Recommendation(
                priority="high",
                category="mail",
                title=f"Контракт штата: {staff.display_name}",
                detail=(
                    f"{'ПРОДЛЕВАТЬ' if keep else 'МОЖНО ОТКАЗАТЬ'}. {impact}. "
                    f"Оффер {salary:,} / {months} мес. "
                    f"{'Сотрудник уже согласен.' if agreed else 'Идут переговоры.'}"
                ),
                meta={"person": staff.display_name, "keep": keep, "overall": staff.overall},
            )
        )
        return recs

    player = save.get_player_by_nick(person_name)
    if player:
        recs.append(
            Recommendation(
                priority="high",
                category="mail",
                title=f"Контракт игрока: {player.nick}",
                detail=(
                    f"{explain_player_score(player, save.get_roster())}. "
                    f"Зарплата оффера {(offer.salary if offer else 0):,}. "
                    f"{'Игрок согласен.' if agreed else 'Нужно решение.'}"
                ),
            )
        )
        return recs

    recs.append(
        Recommendation(
            priority="medium",
            category="mail",
            title=f"Контракт: {person_name}",
            detail="Письмо найдено, но человек не сопоставлен со штатом/составом.",
        )
    )
    return recs


def _analyze_tournament_mail(save: SaveGame, email) -> list[Recommendation]:
    subj = _strip_tags(email.subject)
    body = _strip_tags(email.body)
    low = subj.lower() + " " + body.lower()

    if "завершён" in low or "завершен" in low or "не соответствовала" in low:
        return [
            Recommendation(
                priority="medium",
                category="mail",
                title=subj,
                detail=(
                    "Квалификация/турнир закрыт. Усильте основу, язык и слабые карты, "
                    "прежде чем идти на следующий ивент. Смотрите вкладку «Матч» и «Состав»."
                ),
            )
        ]

    our_power = save.team_power()
    top = save.get_team_standings(8)
    preds: list[str] = []
    for team in top[:5]:
        if team.tag == save.team_tag:
            continue
        their = save.team_power(team.tag)
        if their <= 0 and our_power <= 0:
            continue
        # Compare rating + starter skill
        edge = our_power - their
        rating_gap = team.rating  # higher = stronger org
        if edge >= 8 and rating_gap < 40:
            verdict = "фавориты"
        elif edge >= 0:
            verdict = "ровный бой"
        elif edge >= -10:
            verdict = "андердоги"
        else:
            verdict = "тяжёлый матч"
        preds.append(
            f"{team.tag} (рейтинг {team.rating}, сила {their:.0f}): {verdict}"
        )

    invite = "приглаш" in low or "регистрац" in low or "квалификац" in low
    prep = build_tournament_prep(save)
    title = subj if len(subj) < 90 else subj[:87] + "..."
    detail_parts = [
        body[:180].replace("\r", " ").strip(),
        f"Сила нашей основы ~{our_power:.0f}.",
        prep["detail"],
    ]
    if invite:
        detail_parts.insert(
            0,
            "Это приглашение/напоминание по турниру — проверьте регистрацию и готовность состава.",
        )
    if preds:
        detail_parts.append("Предикты vs топ: " + "; ".join(preds[:4]))

    return [
        Recommendation(
            priority="high" if invite or prep["priority"] == "high" else "medium",
            category="mail",
            title=title,
            detail=" ".join(detail_parts),
            meta={
                "kind": "tournament_prep",
                "our_power": round(our_power, 1),
                "maps": prep["maps"],
                "lineup": prep["lineup"],
                "staff_ok": prep["staff_ok"],
                "pick": prep["pick"],
                "veto": prep["veto"],
                "transfers": prep["transfers"],
            },
        )
    ]


def _analyze_scout_email(save: SaveGame, email, roster: list) -> list[Recommendation]:
    recs: list[Recommendation] = []
    if not email.player_nicks:
        return recs

    weakest = pick_weakest_roster_player(roster, starters_only=True)
    target_role = weakest.role if weakest else None
    scored = []
    for nick in email.player_nicks:
        player = save.get_player_by_nick(nick)
        if not player:
            continue
        total, _ = score_player(player, roster, target_role=target_role)
        chance = save.estimate_transfer_accept_chance(player)
        scored.append((total, chance, player))

    if not scored:
        return [
            Recommendation(
                priority="medium",
                category="scout",
                title="Отчёт скаута без распознанных игроков",
                detail=_strip_tags(email.subject),
            )
        ]

    scored.sort(key=lambda x: x[0], reverse=True)
    recs.append(
        Recommendation(
            priority="high",
            category="scout",
            title="Отчёт скаута: кого брать",
            detail=(
                f"Найдено игроков: {len(scored)}. Учитываются skill, роль, язык, "
                f"статус, лок трансфера и шанс сделки."
            ),
        )
    )
    for total, chance, player in scored[:3]:
        replace = weakest.nick if weakest else "?"
        lock = ""
        if player.transfer_locked and player.transfer_unlock:
            lock = f" ЛОК до {player.transfer_unlock.strftime('%d.%m.%Y')} — переговоры недоступны."
            chance = 0
        fair = save.suggest_buy_fee(player) if not player.transfer_locked else 0
        recs.append(
            Recommendation(
                priority="high" if total > (score_player(weakest, roster)[0] if weakest else 0) and not player.transfer_locked else "medium",
                category="scout",
                title=f"{'Ждать' if player.transfer_locked else 'Рассмотреть'}: {player.nick} (~{chance}%)",
                detail=(
                    f"{explain_player_score(player, roster, target_role=target_role)}. "
                    f"Шанс ~{chance}%. Зарплата {player.salary:,}, цель по цене ~{fair:,}. "
                    f"Может заменить {replace}.{lock}"
                ),
                meta={"nick": player.nick, "chance": chance, "score": round(total, 1), "locked": player.transfer_locked},
            )
        )
    return recs


def _resolve_offer(email, offers: dict, player_nick: str):
    for uid in email.offer_uuids:
        if uid in offers:
            return offers[uid]
    player_offers = [o for o in offers.values() if o.player_nick == player_nick]
    if player_offers:
        return max(player_offers, key=lambda o: (o.is_active, o.negotiation_round, o.offer_value))
    return None


def _analyze_transfer_by_tags(save: SaveGame, email, offers: dict, roster: list) -> list[Recommendation]:
    player_match = re.search(r'player:([^"<>]+)', email.subject, re.I)
    nick = player_match.group(1) if player_match else "?"
    offer = _resolve_offer(email, offers, nick)
    if not offer:
        return []
    if offer.buyer_team == save.team_tag:
        return _analyze_our_buy_email(save, email, offers, roster)
    if offer.seller_team == save.team_tag:
        return _analyze_sale_of_our_player_email(save, email, offers, roster)
    return []


def _analyze_sale_of_our_player_email(save: SaveGame, email, offers: dict, roster: list) -> list[Recommendation]:
    """Someone wants to buy OUR player (we are seller)."""
    recs: list[Recommendation] = []
    player_match = re.search(r'player:([^"<>]+)', email.subject, re.I)
    player_nick = player_match.group(1) if player_match else "?"
    offer = _resolve_offer(email, offers, player_nick)
    player = save.get_player_by_nick(player_nick)
    if not player:
        return recs

    weak = pick_weakest_roster_player(roster, starters_only=True)
    should_sell = weak and player.nick == weak.nick
    total, _ = score_player(player, roster)
    body = _strip_tags(email.body).lower()
    unwilling = any(
        k in body
        for k in ("не хочу", "не хочет", "не могу согласиться", "отклон", "низк")
    )
    if offer and not offer.player_willing:
        unwilling = True

    ask = save.suggest_sell_fee(player, offer.offer_value if offer else 0)
    buyer = offer.buyer_team if offer else "?"
    fee = offer.fee if offer else 0
    value = offer.offer_value if offer else 0
    counter = (
        suggest_counter(
            offer,
            direction="sell",
            fair_fee=ask,
            fair_salary=offer.salary,
        )
        if offer
        else None
    )
    counter_advice = (
        format_counter_advice(counter)
        if counter and counter.get("action") != "ACCEPT"
        else ""
    )

    recs.append(
        Recommendation(
            priority="high",
            category="transfer",
            title=f"Оффер на НАШЕГО {player_nick} от {buyer}",
            detail=(
                f"Они покупают у нас. Fee {fee:,}, value {value:,}, "
                f"зарплата {(offer.salary if offer else 0):,}. "
                f"Адекватная цена продажи ~{ask:,}. "
                f"{counter_advice or ('Клуб/игрок упирается в сумму — контрите выше.' if unwilling else 'Можно торговаться.')}"
            ),
            meta={"direction": "sell", "ask": ask, "counter": counter or {}},
        )
    )
    if should_sell or player.morale < 35 or player.status in (3, 4, 5):
        recs.append(
            Recommendation(
                priority="high",
                category="transfer",
                title=f"Рекомендация: ПРОДАТЬ {player_nick}",
                detail=(
                    f"Слабое/проблемное звено ({total:.1f}), мораль {player.morale}, "
                    f"{player.status_name}. Принимайте от {buyer} от ~{ask:,} или контрите."
                ),
            )
        )
    elif value >= ask * 0.9 or fee >= ask * 0.9:
        recs.append(
            Recommendation(
                priority="medium",
                category="transfer",
                title=f"Можно продать {player_nick}",
                detail=f"Цена около цели {ask:,}. Продавайте, если нужен бюджет/слот.",
            )
        )
    else:
        recs.append(
            Recommendation(
                priority="medium",
                category="transfer",
                title=f"Держать {player_nick}",
                detail=(
                    f"Полезен (роль {role_name(player.role)}, skill {player.skill:.0f}). "
                    f"Контр до ~{ask:,} или отказ."
                ),
            )
        )
    return recs


def _analyze_staff_transfer_email(
    save: SaveGame,
    email,
    offers: dict,
    offers_by_person: dict,
    staff_uid: str,
) -> list[Recommendation]:
    """Incoming/outgoing transfer of staff (link=staff:uuid)."""
    from .person_eval import evaluate_staff_member

    staff = save.get_staff_by_uid(staff_uid)
    if not staff:
        return [
            Recommendation(
                priority="medium",
                category="transfer",
                title="Трансфер штата (не найден)",
                detail=f"UID {staff_uid[:8]}… не сопоставлен со SlotData штата.",
            )
        ]

    offer = None
    for uid in email.offer_uuids:
        if uid in offers:
            offer = offers[uid]
            break
    if not offer:
        offer = offers_by_person.get(staff_uid)

    body = _strip_tags(email.body)
    body_low = body.lower()
    we_sell = bool(offer and offer.seller_team == save.team_tag)
    we_buy = bool(offer and offer.buyer_team == save.team_tag)
    if not offer:
        we_sell = staff.team == save.team_tag

    fee = offer.fee if offer else 0
    salary = offer.salary if offer else 0
    buyer = offer.buyer_team if offer else (_extract_buyer_from_body(email.body) or "?")
    seller = offer.seller_team if offer else (staff.team or "?")
    expires = (
        offer.expires.strftime("%d.%m.%Y")
        if offer and offer.expires
        else "?"
    )
    verdict = evaluate_staff_member(save, staff)
    role = verdict.role
    person_name = staff.display_name or _person_label_from_mail(save, email)

    if we_sell:
        # Change The Game wants Justin for fee 4k / salary 40.3k — that's THEIR payroll ask context
        sell_ok = verdict.verdict in ("REPLACE", "DELAY", "SELL") or staff.overall < 55
        fair_fee = max(2000, int(staff.overall * 150))
        advice = (
            "ОТПУСКАТЬ — роль слабая / рынок глубже, апгрейд штата важнее удержания."
            if sell_ok
            else "Держать, если штат критичен; иначе торгуйтесь по fee."
        )
        salary_note = (
            f"Покупатель ставит ЗП {salary:,} у себя — на наш бюджет это не расход, "
            f"смотрите fee {fee:,} (цель ≥{fair_fee:,}) и дату до {expires}."
            if fee or salary
            else f"Детали оффера в письме от {buyer}; откройте вложение в игре."
        )
        return [
            Recommendation(
                priority="high",
                category="transfer",
                title=f"Продажа штата: {person_name} ({role}) → {buyer}",
                detail=(
                    f"{advice} {verdict.as_text()} "
                    f"Оффер: fee {fee:,}, их ЗП {salary:,}, срок до {expires}. {salary_note} "
                    f"{'Письмо выглядит как готовая сделка.' if _body_deal_ready(body_low) else ''}"
                ),
                meta={
                    "direction": "sell_staff",
                    "uid": staff_uid,
                    "name": person_name,
                    "buyer": buyer,
                    "fee": fee,
                    "salary": salary,
                    "verdict": verdict.verdict,
                },
            )
        ]

    # We buy staff
    return [
        Recommendation(
            priority="high",
            category="transfer",
            title=f"Покупка штата: {person_name} ({role}) у {seller}",
            detail=(
                f"{'БРАТЬ' if staff.overall >= 60 else 'Смотреть OVR'}. "
                f"OVR {staff.overall:.0f}. Fee {fee:,}, ЗП {salary:,}, до {expires}. "
                f"Покупатель/контрагент: {buyer}. {verdict.as_text()}"
            ),
            meta={"direction": "buy_staff", "uid": staff_uid, "name": person_name},
        )
    ]


def _analyze_our_buy_email(save: SaveGame, email, offers: dict, roster: list) -> list[Recommendation]:
    """We are buying a player from another club."""
    recs: list[Recommendation] = []
    player_match = re.search(r'player:([^"<>]+)', email.subject, re.I)
    player_nick = player_match.group(1) if player_match else None

    offer = None
    for uid in email.offer_uuids:
        if uid in offers:
            offer = offers[uid]
            break
    if not offer and player_nick:
        offer = _resolve_offer(email, offers, player_nick)
    if not offer:
        return recs

    player = save.get_player_by_nick(offer.player_nick)
    if not player:
        return recs

    body = _strip_tags(email.body).lower()
    deal_ready = _body_deal_ready(body)
    seller_pushback = any(
        k in body
        for k in (
            "не могу согласиться",
            "немного низк",
            "считаем сумму низкой",
            "предложение слишком низк",
            "отклоняем",
        )
    )
    if "не хочу переходить" in body or "игрок не хочет" in body:
        seller_pushback = True
    if offer and offer.is_active and offer.negotiation_round >= 1:
        if "обновлённ" in body or "обновленн" in body or "пересмотренн" in body:
            seller_pushback = False
    if deal_ready:
        seller_pushback = False

    # Hard lock only if calendar-locked AND no active offer (active offer = talks open)
    calendar_lock = save.calendar_transfer_lock(player)
    if calendar_lock and not offer.is_active and not deal_ready:
        unlock = (
            player.transfer_unlock.strftime("%d.%m.%Y")
            if player.transfer_unlock
            else "?"
        )
        return [
            Recommendation(
                priority="high",
                category="transfer",
                title=f"Покупка {player.nick}: переговоры недоступны до {unlock}",
                detail=(
                    f"Игрок недавно в {player.team or offer.seller_team}. "
                    f"Не жмите сделку сейчас — лок до {unlock}. "
                    f"{explain_player_score(player, roster)}"
                ),
                meta={"direction": "buy", "locked": True},
            )
        ]

    weakest = pick_weakest_roster_player(roster, starters_only=True)
    gain = score_player(player, roster, target_role=player.role)[0]
    loss = score_player(weakest, roster)[0] if weakest else 0
    # Fee suggestion even if calendar soft-lock (offer already live)
    fair = save.suggest_buy_fee(player) or max(3000, int(player.skill * 200))
    chance = save.estimate_transfer_accept_chance(player, offer.fee, offer.salary)
    if deal_ready:
        chance = max(chance, 85)
    if seller_pushback:
        chance = max(5, chance - 15)

    useful = gain > loss + 5
    price_ok = offer.fee >= fair * 0.85
    counter = suggest_counter(
        offer,
        direction="buy",
        fair_fee=fair,
        fair_salary=player.salary,
        deal_ready=deal_ready,
        seller_pushback=seller_pushback or not price_ok,
    )
    counter_advice = (
        format_counter_advice(counter)
        if counter.get("action") != "ACCEPT"
        else ""
    )
    transfer_date = (
        offer.expires.strftime("%d.%m.%Y") if offer.expires else "?"
    )
    soft_lock = ""
    if calendar_lock and player.transfer_unlock:
        soft_lock = (
            f" Календарный лок до {player.transfer_unlock.strftime('%d.%m.%Y')}, "
            f"но оффер уже активен — можно закрывать, если условия ок."
        )

    status = (
        "ПРОДАВЕЦ ГОТОВ — подтверждайте."
        if deal_ready
        else ("Продавец упирается." if seller_pushback else "Идут переговоры.")
    )
    recs.append(
        Recommendation(
            priority="high" if useful or deal_ready else "medium",
            category="transfer",
            title=f"Наша покупка: {player.nick} у {offer.seller_team} (~{chance}%)",
            detail=(
                f"{'БРАТЬ' if useful or deal_ready else 'Сомнительно'}. {status} "
                f"{explain_player_score(player, roster)}. "
                f"Fee {offer.fee:,}, зарплата {offer.salary:,}, дата/срок ~{transfer_date}. "
                f"Адекватная цена ~{fair:,}. "
                f"{counter_advice} "
                f"Шанс ~{chance}%.{soft_lock}"
            ),
            meta={
                "direction": "buy",
                "chance": chance,
                "fair_fee": fair,
                "nick": player.nick,
                "deal_ready": deal_ready,
                "salary": offer.salary,
                "counter": counter,
            },
        )
    )
    return recs
