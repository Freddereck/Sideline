from __future__ import annotations

import re

from ..memory import (
    ingest_market_from_save,
    ingest_sponsor_rejections_from_save,
    recent_moves,
)
from ..models import Recommendation
from ..save_loader import SaveGame, role_name
from ..staff_types import staff_impact_summary, staff_role_name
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


def _staff_label(staff) -> str:
    """Real name + nick — game mail often leaves staff <link> text empty."""
    name = (staff.display_name or "").strip()
    nick = (staff.nick or "").strip()
    if name and nick and nick.lower() not in name.lower():
        return f"{name} «{nick}»"
    return name or nick or (staff.uid[:8] if getattr(staff, "uid", None) else "?")


def _mail_link_text_empty(raw: str, kind: str = "staff") -> bool:
    """True when game wrote <link=\"staff:uuid\"><u></u></link> with no visible name."""
    if kind == "staff":
        return bool(
            re.search(
                r'<link="staff:[^"]+">\s*(?:<color[^>]*>)?\s*<u>\s*</u>',
                raw or "",
                re.I,
            )
        )
    return bool(
        re.search(
            r'<link="player:[^"]+">\s*(?:<color[^>]*>)?\s*<u>\s*</u>',
            raw or "",
            re.I,
        )
    )


def _person_label_from_mail(save: SaveGame, email) -> str:
    """Resolve empty <link> display names from staff:/player: tags."""
    raw = (email.subject or "") + "\n" + (email.body or "")
    staff_uid = _extract_staff_uid(raw)
    if staff_uid:
        st = save.get_staff_by_uid(staff_uid)
        if st:
            return _staff_label(st)
    m = re.search(r'player:([^"<>]+)', raw, re.I)
    if m:
        nick = m.group(1).strip()
        # Prefer full roster nick (UI often shows truncated «pr» for pr_silva)
        p = save.get_player_by_nick(nick)
        if p:
            return p.nick
        # Prefix match on roster / known offers
        for cand in save.get_roster():
            if cand.nick.lower().startswith(nick.lower()) and len(nick) >= 2:
                return cand.nick
        return nick
    stripped = _strip_tags(email.subject or "")
    m2 = re.search(r"трансферу\s*[–\-—]\s*(.+)$", stripped, re.I)
    if m2 and m2.group(1).strip():
        return m2.group(1).strip()
    return "?"


def _extract_player_nick_from_mail(save: SaveGame, email) -> str | None:
    """Full player nick from player: link, offer uuid, or body «трансфера X»."""
    raw = (email.subject or "") + "\n" + (email.body or "")
    m = re.search(r'player:([^"<>]+)', raw, re.I)
    if m:
        nick = m.group(1).strip()
        p = save.get_player_by_nick(nick)
        if p:
            return p.nick
        for cand in save.get_roster():
            if cand.nick.lower().startswith(nick.lower()) and len(nick) >= 2:
                return cand.nick
        # Global lookup by prefix among free agents / all players is expensive;
        # try offer uuid first.
        if len(nick) >= 3:
            hit = save.get_player_by_nick(nick)
            if hit:
                return hit.nick
        return nick
    for uid in email.offer_uuids:
        for o in save.get_transfer_offers():
            if o.email_uuid == uid and o.player_nick:
                return o.player_nick
    body = _strip_tags(email.body or "")
    m = re.search(
        r"трансфера\s+([A-Za-z0-9_\-\.]+)\s+в\s+нашу",
        body,
        re.I,
    )
    if m:
        return m.group(1).strip()
    label = _person_label_from_mail(save, email)
    return label if label and label != "?" else None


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
    seen_contract_keys: set[str] = set()
    seen_sponsor_media = False

    # Persist market intel from digests / SlotData[5] before per-mail analysis
    try:
        ingest_market_from_save(save)
    except Exception:
        pass
    try:
        ingest_sponsor_rejections_from_save(save)
    except Exception:
        pass

    for email in emails:
        subj = _strip_tags(email.subject).lower()
        body = _strip_tags(email.body).lower()
        if "отчёт скаута" in subj or "отчет скаута" in subj:
            # Only newest scout report
            if any(r.meta and r.meta.get("kind") == "scout_summary" for r in recs):
                continue
            recs.extend(_analyze_scout_email(save, email, roster))
        elif "переговоры по трансферу" in subj:
            staff_uid = _extract_staff_uid(email.subject + " " + email.body)
            player_nick = _extract_player_nick_from_mail(save, email)
            tkey = staff_uid or player_nick or _strip_tags(email.subject)[:40]
            if tkey in seen_transfer_keys:
                continue
            seen_transfer_keys.add(tkey)

            if staff_uid:
                recs.extend(
                    _analyze_staff_transfer_email(
                        save, email, offers, offers_by_person, staff_uid
                    )
                )
            else:
                # Direction from offer / body — NEVER trust attach_type alone
                # (attach 4 is used for both buy and sell threads).
                recs.extend(
                    _analyze_transfer_thread(save, email, offers, roster, player_nick)
                )
        elif "переговоры по контракту" in subj:
            # One rec per person — prefer newest (emails already newest-first)
            ckey = None
            for uid in email.offer_uuids:
                if uid in contracts:
                    ckey = contracts[uid].person_key
                    break
            if not ckey:
                m = re.search(r"контракту\s*[–\-—]\s*(.+)$", _strip_tags(email.subject), re.I)
                ckey = m.group(1).strip() if m else _strip_tags(email.subject)[:40]
            if ckey in seen_contract_keys:
                continue
            # Skip closed/inactive contract threads (already answered)
            offer = None
            for uid in email.offer_uuids:
                if uid in contracts:
                    offer = contracts[uid]
                    break
            if offer and not offer.is_active:
                active_same = any(
                    o.is_active and o.person_key == offer.person_key
                    for o in contracts.values()
                )
                if not active_same and email.is_read:
                    continue
            seen_contract_keys.add(ckey)
            recs.extend(_analyze_contract_email(save, email, contracts))
        elif "спонсорск" in subj or "sponsorship" in subj:
            sponsor_recs = _analyze_sponsor_email(save, email)
            for sr in sponsor_recs:
                if sr.meta and sr.meta.get("kind") == "media_reject":
                    if seen_sponsor_media:
                        continue
                    seen_sponsor_media = True
                recs.append(sr)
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


def _extract_counter_salary(body: str, offer=None) -> int:
    """Parse «моя встречная цифра — $27,500» or use offer.counter_salary."""
    if offer and getattr(offer, "counter_salary", 0):
        return int(offer.counter_salary)
    clean = _strip_tags(body or "")
    m = re.search(
        r"встречн\w*\s+(?:цифр\w*|сумм\w*|предложен\w*)\s*[—\-–:]?\s*\$?\s*([\d\s,\.]+)",
        clean,
        re.I,
    )
    if not m:
        m = re.search(r"\$\s*([\d\s,\.]{3,})", clean)
    if not m:
        return 0
    raw = m.group(1).replace(" ", "").replace(",", "")
    try:
        return int(float(raw))
    except ValueError:
        return 0


def _resolve_contract_offer(save: SaveGame, email, contracts: dict):
    """Find best matching contract offer for a mail thread (UUID often drifts)."""
    offer = None
    for uid in email.offer_uuids:
        if uid in contracts:
            offer = contracts[uid]
            break

    person_key = offer.person_key if offer else None
    if not person_key:
        m = re.search(r"контракту\s*[–\-—]\s*(.+)$", _strip_tags(email.subject), re.I)
        label = m.group(1).strip() if m else ""
        player = save.get_player_by_nick(label) if label else None
        staff = save.get_staff_by_name(label) if label else None
        if player:
            person_key = player.uid or player.nick
        elif staff:
            person_key = staff.uid

    if person_key:
        same = [
            o
            for o in save.get_contract_offers()
            if o.person_key == person_key
            or (offer and o.person_key == offer.person_key)
        ]
        if same:
            # Prefer active, then highest negotiation round / salary
            same.sort(
                key=lambda o: (
                    o.is_active,
                    o.negotiation_round,
                    max(o.salary, o.counter_salary, o.fee),
                ),
                reverse=True,
            )
            offer = same[0]
    elif offer and not offer.is_active:
        for o in contracts.values():
            if o.person_key == offer.person_key and o.is_active:
                offer = o
                break
    return offer


def _contract_accepted(body: str) -> bool:
    """Player/staff says they accept — manager still may need «Подтвердить»."""
    from ..mail_loc import has_intent

    if has_intent("", body, "contract_accept"):
        return True
    low = (body or "").lower().replace("ё", "е")
    # Counters / soft declines that share stems with accept templates.
    if any(
        n in low
        for n in (
            "не полностью удовлетвор",
            "условия не полностью",
            "не готов принять",
            "не готова принять",
            "еще не готов принять",
            "ещё не готов принять",
            "не могу принять",
            "не могу принять его сразу",
            "хотя я не могу принять",
        )
    ):
        return False
    return any(
        k in low
        for k in (
            "принимаю его без",
            "принимаю без",
            "я принимаю",
            "принимаю предложение",
            "принимаю оффер",
            "рад подтвердить принятие",
            "рада подтвердить принятие",
            "подтвердить принятие",
            "рад принять",
            "рада принять",
            "готов принять",
            "готова принять",
            "принять оффер как есть",
            "принять предложение как есть",
            "полностью удовлетворён контрактом",
            "полностью удовлетворена контрактом",
            "полностью удовлетворён",
            "полностью удовлетворена",
            "готов финализировать соглашение",
            "готова финализировать соглашение",
            "полностью доволен и подтверждаю принятие",
            "полностью довольна и подтверждаю принятие",
            "полностью доволен",
            "полностью довольна",
            "всё выглядит в порядке",
            "все выглядит в порядке",
            "согласен с условиями",
            "согласна с условиями",
            "без каких-либо оговорок",
            "completely satisfied with the contract",
            "happy to accept the offer as it stands",
            "happy to accept",
            "i accept",
        )
    )


def _analyze_sponsor_email(save: SaveGame, email) -> list[Recommendation]:
    from ..memory import media_rejection_count
    from .person_eval import format_hire_shortlist, recommend_staff_hire

    body = _strip_tags(email.body)
    low = body.lower()
    # Our outgoing pitch — ignore
    if "будем рады обсудить" in low or "рады обсудить потенциальное" in low:
        return []

    sponsor = ""
    m = re.search(
        r"(?:С уважением|Искренне)\s*,?\s*([A-Za-zА-Яа-я0-9][A-Za-zА-Яа-я0-9 \-]{1,40})",
        body,
        re.I,
    )
    if m:
        sponsor = m.group(1).strip()

    from ..mail_loc import has_intent

    media_reject = has_intent(email.subject or "", body, "sponsor_media_reject") or (
        "медийн" in low or "охватом" in low
    )
    if media_reject:
        n = media_rejection_count()
        staff = save.get_staff(team_only=True)
        has_pr = any(s.staff_type & 32 for s in staff)
        pr_bit = ""
        if not has_pr:
            picks = recommend_staff_hire(save, 32, min_ovr=70, limit=2)
            pr_bit = (
                f"Нет PR — наймите: "
                f"{format_hire_shortlist(picks, staff_type=32, limit=2)}."
            )
        else:
            pr_bit = "PR есть — качайте медиа-KPI и результаты."
        from ..memory import recent_sponsor_rejections

        names = ", ".join(
            r.get("sponsor") or "?"
            for r in recent_sponsor_rejections(8)
            if r.get("reason_code") == "media"
        )[:90]
        return [
            Recommendation(
                priority="high",
                category="sponsor",
                title=f"Медиа-блокер Tier B+ ({n} отказ)",
                detail=(
                    f"Свежий отказ: {sponsor or 'спонсор'}"
                    + (f". Ещё: {names}." if names else ".")
                    + f" {pr_bit} Пока берите C–D."
                ),
                meta={
                    "kind": "media_reject",
                    "sponsor": sponsor,
                    "count": n,
                },
            )
        ]

    if "уже есть активный контракт" in low or (
        "категори" in low and ("только" in low or "сотрудничать" in low)
    ):
        return [
            Recommendation(
                priority="medium",
                category="sponsor",
                title=f"Отказ: категория занята ({sponsor or 'спонсор'})",
                detail=(
                    "У вас уже спонсор в этой категории. "
                    "Либо расторгните/замените текущего, либо целитесь в другую категорию."
                ),
                meta={"kind": "category_taken", "sponsor": sponsor},
            )
        ]

    if "спасибо за вашу заявку" in low and (
        "однако" in low or "хотя" in low or "не можем" in low
    ):
        return [
            Recommendation(
                priority="low",
                category="sponsor",
                title=f"Отказ спонсора: {sponsor or '?'}",
                detail="Заявку отклонили. Смотрите вкладку «Спонсоры» — реалистичные тиры под силу клуба.",
                meta={"kind": "rejected", "sponsor": sponsor},
            )
        ]
    return []


def _contract_walked_away(body: str) -> bool:
    from ..mail_loc import has_intent

    if has_intent("", body, "contract_walkaway"):
        return True
    low = (body or "").lower().replace("ё", "е")
    return any(
        k in low
        for k in (
            "заканчиваю переговоры",
            "позиции по контракту слишком далеки",
            "слишком далеки",
            "после трёх раундов",
            "после трех раундов",
            "прекращаю переговоры",
            "сделка сорвана",
            "отзываю предложение",
            "formally closing off these negotiations",
            "will not be accepting any further offers",
            "closing this file entirely",
        )
    )


def _hire_replace_advice(
    save: SaveGame,
    player,
    roster: list,
    score: float,
) -> str:
    """Who to replace when hiring — never 'replace the only starter' nonsense."""
    starters = [p for p in roster if p.is_starter]
    if player.team == save.team_tag:
        # Renewal of our player — no replace
        return " Продление своего игрока — никого не меняем."

    # Prefer SELL/REPLACE targets, else weakest starter, else bench expand
    from .person_eval import evaluate_player

    sellable = []
    for p in starters:
        v = evaluate_player(save, p)
        if v.verdict in ("SELL", "REPLACE", "BENCH"):
            sellable.append((score_player(p, roster)[0], p, v))
    sellable.sort(key=lambda x: x[0])

    if sellable:
        w_score, weak, v = sellable[0]
        if score > w_score + 3:
            return (
                f" Если брать — менять {weak.nick} "
                f"({weak.role_label}, {v.verdict}, {w_score:.0f} → {score:.0f})."
            )
        return f" Не лучше кандидата на выход {weak.nick} ({w_score:.0f}) — сомнительно."

    if len(starters) < 5:
        return " Слот в основе свободен — можно брать без замены."

    bench = [p for p in roster if p.is_bench or not p.is_starter]
    if len(roster) < 7:
        return " В запас/ротацию — основу не ломать."

    weak = pick_weakest_roster_player(roster, starters_only=True)
    if weak and len(starters) >= 5:
        w_score = score_player(weak, roster)[0]
        if score > w_score + 8:
            return (
                f" Основа укомплектована; апгрейд только вместо {weak.nick} "
                f"({w_score:.0f} → {score:.0f}) или в глубокий запас."
            )
    return " Основа укомплектована — берите только как апгрейд/запас, не «вместо единственного»."


def _analyze_contract_email(save: SaveGame, email, contracts: dict) -> list[Recommendation]:
    from .person_eval import (
        evaluate_staff_member,
        format_hire_shortlist,
        recommend_staff_hire,
    )

    recs: list[Recommendation] = []
    name_match = re.search(r"контракту\s*[–\-—]\s*(.+)$", _strip_tags(email.subject), re.I)
    person_name = name_match.group(1).strip() if name_match else "?"

    offer = _resolve_contract_offer(save, email, contracts)

    staff = save.get_staff_by_name(person_name)
    if staff is None and offer:
        staff = save.get_staff_by_uid(offer.person_key)

    body_raw = _strip_tags(email.body)
    body = body_raw.lower()
    agreed = "согласи" in body or "подтвердить" in body
    accepted = _contract_accepted(body_raw)
    outgoing = bool(getattr(email, "is_outgoing", False)) or (
        "от имени" in body and "рады направить" in body
    )
    our_salary = offer.salary if offer else 0
    months = offer.months if offer else 0
    counter = _extract_counter_salary(body_raw, offer)
    if offer and not counter and offer.counter_salary:
        counter = int(offer.counter_salary)
    # Round-2+ often stores their ask as salary itself
    if offer and offer.negotiation_round >= 2 and offer.salary and not counter:
        # keep salary as ask
        pass
    snap = save.get_budget_snapshot()
    fot = snap.monthly_salaries or 1

    if staff:
        role = staff_role_name(staff.staff_type) if staff.staff_type else "Штат"
        # Hiring free agent (outgoing) vs renewing our staff
        we_hire = outgoing or not staff.team or staff.team != save.team_tag
        if we_hire:
            good = staff.overall >= 70
            action = "ЖДАТЬ ОТВЕТА" if outgoing and not counter and not agreed else (
                "ДОЖАТЬ / ПРИНЯТЬ" if good else "ОТОЗВАТЬ / НЕ БРАТЬ"
            )
            if outgoing and not counter:
                detail = (
                    f"Исходящий оффер ({role}): {our_salary:,} / {months} мес. "
                    f"OVR {staff.overall:.0f}. Это МЫ подали заявку — ждите ответа, не «продлевать»."
                )
                if good:
                    detail += " Кандидат сильный — оффер нормальный, можно чуть поднять ЗП если откажет."
                else:
                    detail += " Слабоват — лучше искать другого."
            else:
                ask = counter or our_salary
                detail = (
                    f"{'Их встречка' if counter else 'Оффер'} {ask:,} / {months} мес, OVR {staff.overall:.0f}. "
                    f"{'Брать.' if good else 'Не брать — рынок глубже.'}"
                )
            recs.append(
                Recommendation(
                    priority="high" if good else "medium",
                    category="mail",
                    title=f"{action}: {staff.display_name} ({role})",
                    detail=detail,
                    meta={
                        "person": staff.display_name,
                        "outgoing": outgoing,
                        "hire": True,
                        "overall": staff.overall,
                        "salary": our_salary,
                        "counter": counter,
                    },
                )
            )
            return recs

        verdict = evaluate_staff_member(save, staff)
        keep = verdict.verdict in ("KEEP", "RENEGOTIATE") and staff.overall >= 55
        if keep:
            action = "ПРИНЯТЬ / ПРОДЛИТЬ"
            alt = ""
        else:
            action = "ОТКАЗАТЬ"
            picks = recommend_staff_hire(
                save,
                staff.staff_type,
                min_ovr=max(60.0, staff.overall + 15),
                max_salary=max(our_salary * 2, 8000) if our_salary else None,
                limit=3,
            )
            alt = f" Вместо него: {format_hire_shortlist(picks, staff_type=staff.staff_type)}."
        recs.append(
            Recommendation(
                priority="high",
                category="mail",
                title=f"{action}: {staff.display_name} ({role})",
                detail=(
                    f"OVR {staff.overall:.0f}, оффер {our_salary:,} / {months} мес. "
                    f"{verdict.summary}{alt} "
                    f"{'Уже согласен в письме.' if agreed else ''}"
                ).strip(),
                meta={
                    "person": staff.display_name,
                    "keep": keep,
                    "outgoing": outgoing,
                    "overall": staff.overall,
                    "action": action,
                },
            )
        )
        return recs

    player = save.get_player_by_nick(person_name)
    if not player and offer:
        player = save.get_player_by_nick(offer.person_key) or save.get_player_by_uid(
            offer.person_key
        )
    if not player:
        m_uid = re.search(r'player:([0-9a-fA-F\-]{36})', email.subject or "", re.I)
        if m_uid:
            player = save.get_player_by_uid(m_uid.group(1))
    if player:
        if player.retired:
            recs.append(
                Recommendation(
                    priority="high",
                    category="mail",
                    title=f"НЕЛЬЗЯ: {player.nick} завершил карьеру",
                    detail=(
                        "Игра не даст предложить контракт. "
                        "Ищите другого на ту же роль во вкладке «Скаутинг»."
                    ),
                    meta={"nick": player.nick, "retired": True, "action": "SKIP"},
                )
            )
            return recs

        roster = save.get_roster()
        ask = counter or our_salary
        we_hire = outgoing or not player.team or player.team != save.team_tag
        scored = score_player(player, roster)
        score = scored[0] if isinstance(scored, tuple) else float(scored)
        replace_bit = _hire_replace_advice(save, player, roster, score) if we_hire else (
            " Продление своего игрока — никого не меняем."
        )

        # Walked away after N rounds — accept button gone
        if _contract_walked_away(body_raw):
            their = counter or ask or our_salary
            mid = int((our_salary + their) / 2) if our_salary and their else int(their * 0.85) if their else 0
            recs.append(
                Recommendation(
                    priority="high",
                    category="mail",
                    title=f"СОРВАНО: {player.nick} ушёл из переговоров",
                    detail=(
                        f"После нескольких раундов позиции слишком далеки — кнопки «принять» уже нет. "
                        f"Их планка была ~{their:,}. "
                        + (
                            f"Новый оффер с нуля: ЗП ≥{their:,} / ≥18–24 мес "
                            f"(или середина ~{mid:,} если готовы торговаться). "
                            if their
                            else "Откройте новый оффер с более высокой ЗП и длинным сроком. "
                        )
                        + "Либо ищите другого на роль."
                        + replace_bit
                    ).strip(),
                    meta={
                        "nick": player.nick,
                        "action": "WALK",
                        "ask": their,
                        "score": round(score, 1),
                    },
                )
            )
            return recs

        # Player accepted — if offer still active, manager must press «Подтвердить»
        if accepted or (
            (not offer or not offer.is_active) and "принимаю" in body
        ):
            terms = (
                f"{our_salary:,} / {months} мес"
                if our_salary and months
                else "условия из последнего оффера"
            )
            on_roster = any(p.nick == player.nick for p in roster)
            still_open = bool(offer and offer.is_active)
            if on_roster and not still_open:
                detail = f"Уже в составе. Контракт закрыт ({terms})."
                title = f"ГОТОВО: {player.nick} в команде"
                prio = "low"
                action = "DONE"
            elif still_open:
                detail = (
                    f"Игрок СОГЛАСЕН ({terms}). Оценка {score:.0f}. "
                    f"В письме жмите «Подтвердить» (зелёная), не «Отклонить»."
                    f"{replace_bit}"
                )
                title = f"ПОДТВЕРДИТЬ: {player.nick} ({terms})"
                prio = "high"
                action = "CONFIRM"
            else:
                detail = (
                    f"Игрок принял оффер ({terms}). Оценка {score:.0f}. "
                    f"Ждите появления в составе."
                    f"{replace_bit}"
                )
                title = f"ПРИНЯТО: {player.nick} — ждать в составе"
                prio = "medium"
                action = "DONE"
            recs.append(
                Recommendation(
                    priority=prio,
                    category="mail",
                    title=title,
                    detail=detail.strip(),
                    meta={
                        "nick": player.nick,
                        "action": action,
                        "salary": our_salary,
                        "months": months,
                        "score": round(score, 1),
                        "confirm": action == "CONFIRM",
                    },
                )
            )
            return recs

        # Affordability
        new_fot = fot - (player.salary if player.team == save.team_tag else 0) + ask
        runway = snap.cash / max(new_fot, 1)
        share = ask / max(fot, 1)
        if ask <= 0 and months <= 0:
            money = "Условия в сейве не прочитались — смотрите цифры в письме/окне контракта."
            verdict = "СВЕРИТЬ В ИГРЕ"
            action_line = "Откройте переговоры в игре и сверьте ЗП/срок."
        elif ask >= fot * 0.9:
            money = f"НЕ ПОТЯНЕМ: ЗП {ask:,} ≈ весь текущий ФОТ ({fot:,})."
            verdict = "ОТКАЗАТЬ"
            action_line = "Откажитесь или контрите сильно вниз."
        elif ask >= fot * 0.5:
            mid = int((our_salary + ask) / 2) if our_salary else int(ask * 0.7)
            money = (
                f"Тяжело: ЗП {ask:,} = {share:.0%} ФОТ. Runway ~{runway:.1f} мес."
            )
            verdict = "КОНТР"
            action_line = f"Контр ~{mid:,} / ≥18 мес (если жалуется на срок)."
        elif runway < 4:
            mid = int((our_salary + ask) / 2) if our_salary else int(ask * 0.85)
            money = f"Касса тонкая (runway ~{runway:.1f} мес при ЗП {ask:,})."
            verdict = "КОНТР / ЖДАТЬ"
            action_line = f"Контр ~{mid:,} или подождите продажи."
        else:
            money = f"Потянем: ЗП {ask:,} ({share:.0%} ФОТ), runway ~{runway:.1f} мес."
            verdict = "ПРИНЯТЬ" if we_hire else "ПРОДЛИТЬ"
            action_line = "Можно принимать в игре."

        if outgoing and not counter and offer and offer.is_active:
            title = f"ЖДАТЬ ОТВЕТА: {player.nick}"
            detail = (
                f"Мы предложили {our_salary:,} / {months} мес. Оценка {score:.0f}. "
                f"Не жать кнопку «принять» — ждите их ответ.{replace_bit}"
            )
        elif counter and (not offer or offer.is_active):
            mid = int((our_salary + counter) / 2) if our_salary else int(counter * 0.7)
            title = f"{verdict}: {player.nick}"
            detail = (
                f"ДЕЙСТВИЕ: {action_line} "
                f"Наш оффер {our_salary:,} → их встречка {counter:,} / {months} мес. "
                f"{money} Цель контр ~{mid:,}.{replace_bit}"
            )
        elif offer and offer.is_active:
            title = f"{verdict}: {player.nick}"
            detail = (
                f"ДЕЙСТВИЕ: {action_line} "
                f"Оффер {our_salary:,} / {months} мес. Оценка {score:.0f}. "
                f"{money}{replace_bit}"
            )
        else:
            title = f"Архив: {player.nick}"
            detail = (
                f"Переговоры неактивны. Последние условия {our_salary:,} / {months} мес. "
                f"Оценка {score:.0f}.{replace_bit}"
            )

        recs.append(
            Recommendation(
                priority="high" if (offer and offer.is_active) else "low",
                category="mail",
                title=title,
                detail=detail.strip(),
                meta={
                    "nick": player.nick,
                    "outgoing": outgoing,
                    "our_salary": our_salary,
                    "counter": counter,
                    "ask": ask,
                    "months": months,
                    "score": round(score, 1),
                    "action": verdict,
                    "active": bool(offer and offer.is_active),
                },
            )
        )
        return recs

    # Unknown person — still label outgoing correctly
    if outgoing:
        recs.append(
            Recommendation(
                priority="medium",
                category="mail",
                title=f"Исходящий оффер: {person_name}",
                detail=(
                    f"Мы предложили {our_salary:,} / {months} мес. Ждём ответа. "
                    f"{'Их встречка ' + f'{counter:,}.' if counter else ''}"
                ).strip(),
                meta={"outgoing": True, "person": person_name, "counter": counter},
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
    from .player_eval import language_bonus

    recs: list[Recommendation] = []
    if not email.player_nicks:
        return recs

    starters = [p for p in roster if p.is_starter] or roster
    replace_queue = []
    from .person_eval import evaluate_player

    for p in starters:
        v = evaluate_player(save, p)
        if v.verdict in ("SELL", "REPLACE", "BENCH"):
            replace_queue.append((score_player(p, roster)[0], p, v))
    replace_queue.sort(key=lambda x: x[0])
    weakest = replace_queue[0][1] if replace_queue else pick_weakest_roster_player(
        roster, starters_only=True
    )
    bench_n = sum(1 for p in roster if p.is_bench or not p.is_starter)
    can_expand = len(starters) < 5 or bench_n < 2

    scored = []
    for nick in email.player_nicks:
        player = save.get_player_by_nick(nick)
        if not player or player.retired:
            continue
        target_role = weakest.role if weakest else player.role
        total, _ = score_player(player, roster, target_role=target_role)
        fair = 0 if player.transfer_locked else (save.suggest_buy_fee(player) or 0)
        sal = max(player.salary, int(player.skill * 40))
        chance = save.estimate_transfer_accept_chance(
            player, offer_fee=fair or None, offer_salary=sal
        )
        chem = language_bonus(player, roster)[1]
        scored.append((total, chance, fair, sal, chem, player))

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
    top = scored[:5]
    best_total, best_chance, best_fair, best_sal, best_chem, best = top[0]
    weak_score = score_player(weakest, roster)[0] if weakest else 0

    if weakest and best_total > weak_score + 3:
        plan = (
            f"Лучший: {best.nick} ({best.role_label}) → вместо {weakest.nick} "
            f"(+{best_total - weak_score:.0f}). "
            f"Оффер: fee ~{best_fair:,}, ЗП ~{best_sal:,}, шанс ~{best_chance}%. "
            f"{best_chem}."
        )
    elif can_expand:
        plan = (
            f"Лучший: {best.nick} ({best.role_label}) — в запас/ротацию "
            f"(основа укомплектована). Fee ~{best_fair:,}, ЗП ~{best_sal:,}."
        )
    else:
        plan = (
            f"Сильных апгрейдов мало. Топ {best.nick} оценка {best_total:.0f} "
            f"vs слабый {weakest.nick if weakest else '—'} {weak_score:.0f}."
        )

    recs.append(
        Recommendation(
            priority="high",
            category="scout",
            title=f"Отчёт скаута: {len(scored)} кандидатов → берите {best.nick}",
            detail=plan,
            meta={"kind": "scout_summary", "best": best.nick, "count": len(scored)},
        )
    )
    for total, chance, fair, sal, chem, player in top[:3]:
        lock = ""
        if player.transfer_locked and player.transfer_unlock:
            lock = f" ЛОК до {player.transfer_unlock.strftime('%d.%m')}."
            chance = 0
        if weakest and total > weak_score + 3:
            slot = f"вместо {weakest.nick}"
        elif can_expand:
            slot = "в запас"
        else:
            slot = "только если продадите слабого"
        recs.append(
            Recommendation(
                priority="high" if total > weak_score + 3 and not player.transfer_locked else "medium",
                category="scout",
                title=f"{player.nick} → {slot} · ~{chance}%",
                detail=(
                    f"{explain_player_score(player, roster, target_role=weakest.role if weakest else None, short=True)}. "
                    f"Предложить fee ~{fair:,}, ЗП ~{sal:,}. {chem}.{lock}"
                ),
                meta={
                    "nick": player.nick,
                    "chance": chance,
                    "score": round(total, 1),
                    "fair_fee": fair,
                    "salary": sal,
                    "replaces": weakest.nick if weakest and total > weak_score + 3 else None,
                },
            )
        )
    return recs


def _resolve_offer(email, offers: dict, player_nick: str):
    for uid in email.offer_uuids:
        if uid in offers:
            return offers[uid]
    if player_nick and player_nick != "?":
        player_offers = [
            o
            for o in offers.values()
            if o.player_nick == player_nick
            or (
                len(player_nick) >= 2
                and o.player_nick.lower().startswith(player_nick.lower())
            )
        ]
        if player_offers:
            return max(
                player_offers,
                key=lambda o: (o.is_active, o.negotiation_round, o.offer_value, o.fee),
            )
    return None


def _analyze_transfer_thread(
    save: SaveGame,
    email,
    offers: dict,
    roster: list,
    player_nick: str | None,
) -> list[Recommendation]:
    """Route buy vs sell using offer sides / body — not attach_type."""
    nick = player_nick or _extract_player_nick_from_mail(save, email) or "?"
    offer = _resolve_offer(email, offers, nick)
    body = _strip_tags(email.body).lower()
    tag = (save.team_tag or "").lower()

    we_sell = False
    we_buy = False
    if offer:
        we_sell = offer.seller_team == save.team_tag
        we_buy = offer.buyer_team == save.team_tag
    if not we_sell and not we_buy:
        # Body heuristics
        if "в нашу организацию" in body or "в нашу команду" in body:
            # They want OUR player
            we_sell = True
        elif "от имени" in body and tag and tag in body:
            we_buy = True
        elif nick and nick != "?":
            p = save.get_player_by_nick(nick)
            if p and p.team == save.team_tag:
                we_sell = True
            elif p and p.team and p.team != save.team_tag:
                we_buy = True

    if we_sell:
        return _analyze_sale_of_our_player_email(save, email, offers, roster, nick)
    if we_buy:
        return _analyze_our_buy_email(save, email, offers, roster, nick)
    return [
        Recommendation(
            priority="medium",
            category="transfer",
            title=f"Трансфер: {nick}",
            detail="Не удалось определить покупка/продажа — откройте письмо в игре.",
            meta={"nick": nick},
        )
    ]


def _analyze_transfer_by_tags(save: SaveGame, email, offers: dict, roster: list) -> list[Recommendation]:
    nick = _extract_player_nick_from_mail(save, email)
    return _analyze_transfer_thread(save, email, offers, roster, nick)


def _analyze_sale_of_our_player_email(
    save: SaveGame,
    email,
    offers: dict,
    roster: list,
    player_nick: str | None = None,
) -> list[Recommendation]:
    """Someone wants to buy OUR player (we are seller)."""
    recs: list[Recommendation] = []
    if not player_nick:
        player_nick = _extract_player_nick_from_mail(save, email) or "?"
    offer = _resolve_offer(email, offers, player_nick)
    if offer and offer.player_nick:
        player_nick = offer.player_nick
    player = save.get_player_by_nick(player_nick)
    if not player and player_nick and player_nick != "?":
        # prefix on roster
        for cand in roster:
            if cand.nick.lower().startswith(player_nick.lower()):
                player = cand
                player_nick = cand.nick
                break
    if not player:
        return [
            Recommendation(
                priority="high",
                category="transfer",
                title=f"ПРОДАЖА: оффер на {player_nick}",
                detail=(
                    "Кто-то хочет купить нашего игрока, но ник не сопоставился. "
                    "Смотрите «Условия сделки» в письме."
                ),
                meta={"direction": "sell", "nick": player_nick},
            )
        ]

    from .person_eval import evaluate_player

    verdict = evaluate_player(save, player)
    should_sell = verdict.verdict in ("SELL", "REPLACE", "BENCH")
    total, _ = score_player(player, roster)
    body = _strip_tags(email.body).lower()
    unwilling = any(
        k in body
        for k in ("не хочу", "не хочет", "не могу согласиться", "отклон", "низк")
    )
    if offer and not offer.player_willing:
        unwilling = True

    ask = save.suggest_sell_fee(player, offer.offer_value if offer else 0)
    buyer = offer.buyer_team if offer else (_extract_buyer_from_body(email.body) or "?")
    fee = offer.fee if offer else 0
    value = offer.offer_value if offer else 0
    salary = offer.salary if offer else 0
    counter = (
        suggest_counter(
            offer,
            direction="sell",
            fair_fee=ask,
            fair_salary=salary,
        )
        if offer
        else None
    )
    counter_advice = (
        format_counter_advice(counter)
        if counter and counter.get("action") != "ACCEPT"
        else ""
    )

    if should_sell:
        action = "ПРОДАТЬ"
        tip = f"Слабое звено ({verdict.verdict}). Цель fee ≥{ask:,}."
    elif fee >= ask * 0.9 or value >= ask * 0.9:
        action = "МОЖНО ПРОДАТЬ"
        tip = f"Цена около цели {ask:,}."
    else:
        action = "ДЕРЖАТЬ / КОНТР"
        tip = f"Контр fee до ~{ask:,} или отказ — их ЗП {salary:,} это их расход, не наш."

    expires = (
        offer.expires.strftime("%d.%m.%Y")
        if offer and offer.expires
        else "?"
    )
    replace_bit = _sale_replace_plan(save, player, roster)

    recs.append(
        Recommendation(
            priority="high",
            category="transfer",
            title=f"{action}: {player_nick} → {buyer} (наша продажа)",
            detail=(
                f"Они покупают у нас до {expires}. "
                f"Fee (выкуп) {fee:,}"
                + (f" / value {value:,}" if value else "")
                + f"; их ЗП игроку {salary:,}/мес (платит покупатель, не мы). "
                f"Адекватный fee ~{ask:,}. {tip} "
                f"{counter_advice} "
                f"{replace_bit} "
                f"{'Клуб/игрок упирается.' if unwilling else ''}"
            ).strip(),
            meta={
                "direction": "sell",
                "ask": ask,
                "nick": player_nick,
                "buyer": buyer,
                "fee": fee,
                "their_salary": salary,
                "expires": expires,
                "counter": counter or {},
                "verdict": verdict.verdict,
                "should_sell": should_sell,
            },
        )
    )
    return recs


def _sale_replace_plan(save: SaveGame, player, roster: list) -> str:
    """If we sell this player — who covers the slot from bench / market hint."""
    from .person_eval import evaluate_player
    from .player_eval import score_player

    score, _ = score_player(player, roster)
    slot = "основа" if player.is_starter else "запас"
    same_role = [
        p
        for p in roster
        if p.nick != player.nick
        and (
            p.role == player.role
            or p.secondary_role == player.secondary_role
            or (player.is_igl and p.is_igl)
        )
    ]
    same_role.sort(key=lambda p: score_player(p, roster)[0], reverse=True)
    bits = [f"Сейчас {player.nick}: {slot}, оценка {score:.0f}, {player.role_label}."]
    if same_role:
        best = same_role[0]
        bscore, _ = score_player(best, roster)
        if player.is_starter:
            bits.append(
                f"Если продаёте — в основу с запаса/ротации: {best.nick} "
                f"({best.role_label}, оценка {bscore:.0f})"
                + (
                    ", закрывает роль."
                    if bscore + 3 >= score
                    else f" — слабее на {score - bscore:.0f}, нужен рынок."
                )
            )
        else:
            bits.append(
                f"На запасе дублёр {best.nick} ({bscore:.0f}) — продажа менее болезненна."
            )
    else:
        bits.append(
            f"Дублёра роли {player.role_label} в составе нет — перед продажей "
            f"нужен скаут/FA на эту роль."
        )

    # Keep/sell framing from verdict already; add market depth hint
    v = evaluate_player(save, player)
    if v.verdict in ("KEEP",) and player.is_starter:
        bits.append("Ключевой для основы — продавать только за fee заметно выше цели.")
    elif v.verdict in ("SELL", "REPLACE", "BENCH"):
        bits.append("По вкладу продажа логична, если fee близко к цели.")
    return " ".join(bits)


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
    person_name = _staff_label(staff)
    raw_mail = (email.subject or "") + "\n" + (email.body or "")
    blank_name = _mail_link_text_empty(raw_mail, "staff")
    blank_note = (
        f"В письме игры имя пустое (баг UI) — это {person_name}, UID {staff_uid[:8]}…. "
        if blank_name
        else ""
    )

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
                    f"{blank_note}{advice} {verdict.as_text()} "
                    f"Оффер: fee {fee:,}, их ЗП {salary:,}, срок до {expires}. {salary_note} "
                    f"{'Письмо выглядит как готовая сделка.' if _body_deal_ready(body_low) else ''}"
                ),
                meta={
                    "direction": "sell_staff",
                    "uid": staff_uid,
                    "name": person_name,
                    "nick": staff.nick,
                    "buyer": buyer,
                    "fee": fee,
                    "salary": salary,
                    "verdict": verdict.verdict,
                    "blank_ingame_name": blank_name,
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
                f"{blank_note}"
                f"{'БРАТЬ' if staff.overall >= 60 else 'Смотреть OVR'}. "
                f"OVR {staff.overall:.0f}. Fee {fee:,}, ЗП {salary:,}, до {expires}. "
                f"Покупатель/контрагент: {buyer}. {verdict.as_text()}"
            ),
            meta={
                "direction": "buy_staff",
                "uid": staff_uid,
                "name": person_name,
                "nick": staff.nick,
                "blank_ingame_name": blank_name,
            },
        )
    ]


def _analyze_our_buy_email(
    save: SaveGame,
    email,
    offers: dict,
    roster: list,
    player_nick: str | None = None,
) -> list[Recommendation]:
    """We are buying a player from another club."""
    recs: list[Recommendation] = []
    if not player_nick:
        player_nick = _extract_player_nick_from_mail(save, email)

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

    # Safety: if somehow seller is us, this is a sale
    if offer.seller_team == save.team_tag:
        return _analyze_sale_of_our_player_email(
            save, email, offers, roster, offer.player_nick
        )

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
                    f"{explain_player_score(player, roster, short=True)}"
                ),
                meta={"direction": "buy", "locked": True},
            )
        ]

    weakest = pick_weakest_roster_player(roster, starters_only=True)
    gain = score_player(player, roster, target_role=player.role)[0]
    loss = score_player(weakest, roster)[0] if weakest else 0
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
    replace_bit = ""
    if useful and weakest:
        replace_bit = f" Цель замены: {weakest.nick}."
    recs.append(
        Recommendation(
            priority="high" if useful or deal_ready else "medium",
            category="transfer",
            title=f"Наша покупка: {player.nick} у {offer.seller_team} (~{chance}%)",
            detail=(
                f"{'БРАТЬ' if useful or deal_ready else 'Сомнительно'}. {status} "
                f"{explain_player_score(player, roster, short=True)}. "
                f"Fee {offer.fee:,}, зарплата {offer.salary:,}, дата/срок ~{transfer_date}. "
                f"Адекватная цена ~{fair:,}. "
                f"{counter_advice} "
                f"Шанс ~{chance}%.{replace_bit}{soft_lock}"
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
    return recs
