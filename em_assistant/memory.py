from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .models import PlayerProfile
from .save_loader import SaveGame, role_name

INTEL_DIR = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "EMAssistant"
    if os.environ.get("LOCALAPPDATA")
    else Path.home() / ".em_assistant"
)
CHAT_ACK_PATH = INTEL_DIR / "chat_acks.json"
MARKET_PATH = INTEL_DIR / "market_intel.json"


def _ensure_dir() -> None:
    INTEL_DIR.mkdir(parents=True, exist_ok=True)


def _load_json(path: Path, default: Any) -> Any:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    return default


def _save_json(path: Path, data: Any) -> None:
    _ensure_dir()
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --- Chat acknowledgements (save often lags after in-game reply) ---

def _chat_key(person_key: str, scenario_id: int) -> str:
    return f"{person_key}|{scenario_id}"


def is_chat_acked(slot_id: str, person_key: str, scenario_id: int) -> bool:
    data = _load_json(CHAT_ACK_PATH, {})
    slot = data.get(str(slot_id), {})
    return _chat_key(person_key, scenario_id) in slot


def ack_chat(
    slot_id: str,
    person_key: str,
    scenario_id: int,
    *,
    person_name: str = "",
    choice: str = "",
) -> None:
    data = _load_json(CHAT_ACK_PATH, {})
    slot = data.setdefault(str(slot_id), {})
    slot[_chat_key(person_key, scenario_id)] = {
        "person_key": person_key,
        "person_name": person_name,
        "scenario_id": scenario_id,
        "choice": choice,
        "acked_at": _now_iso(),
    }
    _save_json(CHAT_ACK_PATH, data)


def ack_all_pending(save: SaveGame) -> int:
    """Mark all currently pending dialogues as answered in local memory."""
    n = 0
    for msg in save.get_pending_dialogues(include_acked=True):
        if is_chat_acked(save.slot_id, msg.person_key, msg.scenario_id):
            continue
        ack_chat(
            save.slot_id,
            msg.person_key,
            msg.scenario_id,
            person_name=msg.person_name,
        )
        n += 1
    return n


def prune_stale_acks(save: SaveGame) -> None:
    """Drop acks whose dialogue node is gone / already answered in save."""
    data = _load_json(CHAT_ACK_PATH, {})
    slot = data.get(str(save.slot_id))
    if not slot:
        return
    live_pending = {
        _chat_key(m.person_key, m.scenario_id)
        for m in save.get_pending_dialogues(include_acked=True)
    }
    # Keep acks only while save still shows them as pending (or briefly after)
    # Actually: keep ack until save no longer lists as pending — then can remove
    changed = False
    for key in list(slot.keys()):
        if key not in live_pending:
            # Dialogue cleared in save — ack no longer needed
            del slot[key]
            changed = True
    if changed:
        _save_json(CHAT_ACK_PATH, data)


# --- Market intelligence ---

def load_market_intel() -> dict:
    return _load_json(
        MARKET_PATH,
        {"version": 1, "moves": [], "players": {}, "updated_at": None},
    )


def save_market_intel(data: dict) -> None:
    data["updated_at"] = _now_iso()
    _save_json(MARKET_PATH, data)


def _player_snapshot(save: SaveGame, nick: str) -> dict:
    p = save.get_player_by_nick(nick)
    if not p:
        return {"nick": nick}
    return {
        "nick": p.nick,
        "team": p.team,
        "role": p.role_label,
        "role_id": p.role,
        "skill": round(p.skill, 1),
        "overall": round(p.overall, 1),
        "salary": p.salary,
        "age": p.age,
        "country": p.country,
        "morale": p.morale,
        "status": p.status_name,
        "market_value": p.market_value,
    }


def _upsert_move(data: dict, move: dict) -> bool:
    mid = move["id"]
    for i, existing in enumerate(data["moves"]):
        if existing.get("id") == mid:
            # merge richer fields
            merged = {**existing, **{k: v for k, v in move.items() if v not in (None, "", 0)}}
            data["moves"][i] = merged
            nick = merged.get("nick")
            if nick:
                data["players"][nick] = {
                    **data["players"].get(nick, {}),
                    **merged.get("player", {}),
                    "last_move_id": mid,
                    "last_seen": _now_iso(),
                }
            return False
    data["moves"].append(move)
    nick = move.get("nick")
    if nick:
        data["players"][nick] = {
            **data["players"].get(nick, {}),
            **move.get("player", {}),
            "last_move_id": mid,
            "last_seen": _now_iso(),
        }
    return True


def _parse_loan_lines(body: str) -> list[dict]:
    """Parse RU loan lines from digest body."""
    clean = re.sub(r"<[^>]+>", "", body or "")
    out: list[dict] = []
    # KAD1M перешёл в аренду в Esport BERG у BRUTE до 17.07.2026.
    pat = re.compile(
        r"([A-Za-z0-9_\-\.]+)\s+переш[её]л\s+в\s+аренду\s+в\s+(.+?)\s+у\s+(.+?)\s+до\s+(\d{2}\.\d{2}\.\d{4})",
        re.I,
    )
    for m in pat.finditer(clean):
        out.append(
            {
                "nick": m.group(1).strip(),
                "to_team": m.group(2).strip(),
                "from_team": m.group(3).strip(),
                "until": m.group(4).strip(),
                "kind": "loan",
            }
        )
    # Fallback: X перешёл в TEAM у FROM
    pat2 = re.compile(
        r"([A-Za-z0-9_\-\.]+)\s+переш[её]л\s+в\s+(.+?)\s+у\s+(.+?)(?:\s+до\s+(\d{2}\.\d{2}\.\d{4}))?[.\s]",
        re.I,
    )
    for m in pat2.finditer(clean):
        nick = m.group(1).strip()
        if any(x["nick"] == nick for x in out):
            continue
        out.append(
            {
                "nick": nick,
                "to_team": m.group(2).strip(),
                "from_team": m.group(3).strip(),
                "until": (m.group(4) or "").strip(),
                "kind": "transfer",
            }
        )
    return out


def ingest_market_from_save(save: SaveGame) -> dict:
    """Scan mail digests + SlotData[5], persist moves. Returns stats."""
    data = load_market_intel()
    added = 0
    updated = 0

    # Index SlotData[5] by uuid (field 15) and by nick
    by_uid: dict[str, list] = {}
    for row in save.slot_data[5] if len(save.slot_data) > 5 else []:
        if not isinstance(row, list) or len(row) < 9:
            continue
        if len(row) > 15 and row[15]:
            by_uid[str(row[15])] = row

    for email in save.get_emails():
        subj = re.sub(r"<[^>]+>", "", email.subject or "").lower()
        body = email.body or ""
        is_digest = (
            "сегодняшние трансфер" in subj
            or "главные переходы" in subj
            or email.attach_type == 5
        )
        if not is_digest and "перешёл" not in body.lower() and "перешел" not in body.lower():
            continue

        email_date = email.date.isoformat() if email.date else None
        source = "digest"

        # Structured deals via attach UUIDs
        for uid in email.offer_uuids:
            row = by_uid.get(uid)
            if not row:
                continue
            nick = str(row[3] or "")
            if not nick:
                continue
            try:
                fee = int(row[7] or 0)
            except (TypeError, ValueError):
                fee = 0
            try:
                salary = int(row[8] or 0)
            except (TypeError, ValueError):
                salary = 0
            # field[12]==1 → loan: [5]=loan club, [6]=parent; else permanent: [5]=from, [6]=to
            is_loan = bool(row[12]) if len(row) > 12 else False
            club_a = str(row[5] or "")
            club_b = str(row[6] or "")
            if is_loan:
                from_team, to_team = club_b, club_a
                kind = "loan"
            else:
                from_team, to_team = club_a, club_b
                kind = "transfer"
            snap = _player_snapshot(save, nick)
            move = {
                "id": f"deal:{uid}",
                "nick": nick,
                "from_team": from_team,
                "to_team": to_team,
                "fee": fee,
                "salary": salary,
                "age": snap.get("age") or 0,
                "kind": kind,
                "until": None,
                "source": source,
                "email_date": email_date,
                "slot": save.slot_id,
                "player": snap,
                "recorded_at": _now_iso(),
            }
            if _upsert_move(data, move):
                added += 1
            else:
                updated += 1

        # Body loan / free-text lines (enrich fee/salary from SlotData[5] by nick)
        by_nick: dict[str, list] = {}
        for row in by_uid.values():
            n = str(row[3] or "")
            if n:
                by_nick[n] = row

        for loan in _parse_loan_lines(body):
            nick = loan["nick"]
            mid = f"loan:{nick}:{loan.get('to_team')}:{loan.get('until') or email_date}"
            fee = 0
            salary = 0
            row = by_nick.get(nick)
            if row and len(row) > 8:
                try:
                    fee = int(row[7] or 0)
                    salary = int(row[8] or 0)
                except (TypeError, ValueError):
                    pass
            move = {
                "id": mid,
                "nick": nick,
                "from_team": loan.get("from_team"),
                "to_team": loan.get("to_team"),
                "fee": fee,
                "salary": salary,
                "age": 0,
                "kind": loan.get("kind") or "loan",
                "until": loan.get("until"),
                "source": "body",
                "email_date": email_date,
                "slot": save.slot_id,
                "player": _player_snapshot(save, nick),
                "recorded_at": _now_iso(),
            }
            if _upsert_move(data, move):
                added += 1
            else:
                updated += 1

    # Cap history size
    if len(data["moves"]) > 2000:
        data["moves"] = data["moves"][-2000:]

    save_market_intel(data)
    return {"added": added, "updated": updated, "total": len(data["moves"])}


def recent_moves(limit: int = 20) -> list[dict]:
    data = load_market_intel()
    moves = list(data.get("moves") or [])
    moves.sort(key=lambda m: m.get("email_date") or m.get("recorded_at") or "", reverse=True)
    return moves[:limit]


def player_history(nick: str) -> list[dict]:
    data = load_market_intel()
    needle = nick.lower()
    return [
        m
        for m in data.get("moves") or []
        if str(m.get("nick", "")).lower() == needle
    ]


def lookup_player_intel(nick: str) -> Optional[dict]:
    data = load_market_intel()
    return data.get("players", {}).get(nick)


# --- Sponsor rejections (media / category / etc.) ---

def load_sponsor_intel() -> dict:
    data = load_market_intel()
    return data.setdefault(
        "sponsors",
        {"rejections": [], "updated_at": None},
    )


def record_sponsor_rejection(
    *,
    sponsor: str,
    reason: str,
    reason_code: str,
    slot: str = "",
    email_date: str | None = None,
) -> bool:
    """Persist a sponsor rejection. Returns True if newly added."""
    data = load_market_intel()
    block = data.setdefault("sponsors", {"rejections": [], "updated_at": None})
    rejections: list = block.setdefault("rejections", [])
    sid = f"{sponsor}|{reason_code}|{email_date or ''}"
    if any(r.get("id") == sid for r in rejections):
        return False
    rejections.append(
        {
            "id": sid,
            "sponsor": sponsor,
            "reason": reason,
            "reason_code": reason_code,
            "slot": slot,
            "email_date": email_date,
            "recorded_at": _now_iso(),
        }
    )
    if len(rejections) > 200:
        block["rejections"] = rejections[-200:]
    block["updated_at"] = _now_iso()
    save_market_intel(data)
    return True


def recent_sponsor_rejections(limit: int = 10) -> list[dict]:
    data = load_market_intel()
    rows = list((data.get("sponsors") or {}).get("rejections") or [])
    rows.sort(
        key=lambda r: r.get("email_date") or r.get("recorded_at") or "",
        reverse=True,
    )
    return rows[:limit]


def media_rejection_count(limit_scan: int = 50) -> int:
    return sum(
        1
        for r in recent_sponsor_rejections(limit_scan)
        if r.get("reason_code") == "media"
    )


def ingest_sponsor_rejections_from_save(save: SaveGame) -> int:
    """Scan sponsor proposal mails for rejection reasons; persist locally."""
    added = 0
    for email in save.get_emails():
        subj = re.sub(r"<[^>]+>", "", email.subject or "").lower()
        if "спонсорск" not in subj and "sponsorship" not in subj:
            continue
        body = re.sub(r"<[^>]+>", "", email.body or "")
        low = body.lower()
        # Outgoing proposals we sent — skip
        if "будем рады обсудить" in low or "рады обсудить потенциальное" in low:
            continue
        sponsor = _sponsor_name_from_mail(email)
        email_date = email.date.isoformat() if email.date else None
        reason_code = ""
        reason = ""
        if "медийн" in low or "охватом" in low or "media presence" in low:
            reason_code = "media"
            reason = "нужно сильнее медийное присутствие / охват"
        elif "уже есть активный контракт" in low or "категории" in low:
            reason_code = "category_taken"
            reason = "категория уже занята другим спонсором"
        elif "спасибо за вашу заявку" in low and (
            "однако" in low or "хотя" in low or "не можем" in low
        ):
            reason_code = "rejected"
            reason = "заявка отклонена"
        if not reason_code:
            continue
        if record_sponsor_rejection(
            sponsor=sponsor or "?",
            reason=reason,
            reason_code=reason_code,
            slot=save.slot_id,
            email_date=email_date,
        ):
            added += 1
    return added


def _sponsor_name_from_mail(email) -> str:
    """Best-effort sponsor name from sender / signature."""
    sender = getattr(email, "sender", None) or getattr(email, "from_name", None) or ""
    sender = re.sub(r"<[^>]+>", "", str(sender)).strip()
    if sender and "@" not in sender and len(sender) < 40:
        return sender
    body = re.sub(r"<[^>]+>", "", getattr(email, "body", "") or "")
    m = re.search(
        r"(?:С уважением|Искренне|Best regards|Sincerely)[, ]*\s*([A-Za-zА-Яа-я0-9][A-Za-zА-Яа-я0-9 \-]{1,40})",
        body,
        re.I,
    )
    if m:
        return m.group(1).strip()
    # From address local-part domain brand
    m = re.search(r"@([a-z0-9\-]+)\.", str(sender), re.I)
    if m:
        return m.group(1).capitalize()
    return ""
