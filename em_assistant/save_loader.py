from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from glob import glob
from pathlib import Path
from typing import Any, Optional

import msgpack

from .models import (
    BudgetSnapshot,
    ContractOffer,
    DialogueChoice,
    DialogueMessage,
    EmailMessage,
    MapPlayerStats,
    MapResult,
    PlayerProfile,
    SponsorDeal,
    SponsorProfile,
    StaffProfile,
    TeamStanding,
    TransferListing,
    TransferOffer,
)

DEFAULT_SAVE_ROOT = (
    Path(os.environ.get("USERPROFILE", ""))
    / "AppData/LocalLow/NeuronaGames/EsportsManager/Save"
)

ROLE_NAMES = {
    # Legacy / simplified labels — prefer role_label() for UI.
    # Primary field[18]: 1=AWPer, 2=Rifler (Entry is a secondary, not primary).
    1: "AWPer",
    2: "Rifler",
}

# Secondary role field[19] (None/-1 = none / pure primary)
SECONDARY_ROLE_NAMES = {
    0: "Entry",
    1: "Support",
    2: "Lurker",
    8: "2nd Sniper",
}

# Technical roles used in scout filters / lineup needs
TECH_ROLES = ("IGL", "AWPer", "Rifler", "Support", "Lurker", "2nd Sniper", "Entry")

# Keep old ids for score weights that still key off simplified roles
LEGACY_ROLE_NAMES = {
    0: "AWP",
    1: "Entry",
    2: "Rifler",
    3: "Support",
    4: "IGL",
    5: "Lurker",
}

# MapType enum order (IL2CPP): Dust, Inferno, Mirage, Nuke, Overpass, Ancient, Anubis, (+Train)
MAP_NAMES = {
    0: "Dust II",
    1: "Inferno",
    2: "Mirage",
    3: "Nuke",
    4: "Overpass",
    5: "Ancient",
    6: "Anubis",
    7: "Train",
}

# PlayerAttributes keys in SlotData[9][14][0] — order matches in-game
# profile panels (Технические → Ментальные → Физические), verified vs rafity UI.
PLAYER_ATTR_NAMES = {
    0: "Skill",
    1: "AWP",
    2: "Rifle",
    3: "Pistol",
    4: "Grenades",
    5: "Creativity",
    6: "Clutch",
    7: "Tactic",
    8: "Leader",
    9: "Teamwork",
    10: "MoraleAttr",
    11: "Conflict",
    12: "Productivity",
    13: "StressResistance",
    14: "Loyalty",
    15: "Reaction",
    16: "Vision",  # Восприятие / Eyesight
    17: "Immunity",  # Иммунитет
    18: "Strength",
    19: "Endurance",
}

# SponsorType enum (SlotData[16][6])
SPONSOR_TYPE_NAMES = {
    0: "Hardware",
    1: "Peripherals",
    2: "Infrastructure",
    3: "Apparel",
    4: "Consumables",
    5: "Lifestyle",
    6: "Finance",
    7: "Betting",
    8: "Culture",
    9: "Onboarding",
    10: "Automotive",
    11: "Hygiene",
    12: "Logistics",
    13: "Media",
    14: "Travel",
}

# MentalStatusType from SlotData[9][12][0] (game enum order)
# UI short labels: Сосред. after MatchLoss, etc.
MENTAL_STATUS_NAMES = {
    0: "Сломлен",
    1: "Выгор.",
    2: "Раздраж.",
    3: "Подавлен",
    4: "Нервнич.",
    5: "Сосред.",
    6: "Спокоен",
    7: "Счастлив",
    8: "Мотивир.",
    9: "Заряд.",
}

# Approximate GetMentalPercent(MentalStatusType) — 0..100 for scoring
MENTAL_STATUS_PERCENT = {
    0: 10,
    1: 20,
    2: 30,
    3: 40,
    4: 50,
    5: 60,
    6: 70,
    7: 80,
    8: 90,
    9: 100,
}

# PhysicalStatusType from SlotData[9][13][0]
PHYSICAL_STATUS_NAMES = {
    0: "Травмирован",
    1: "Болен",
    2: "Отпуск",
    3: "На ивенте",
    4: "Активен",
}

# Back-compat alias (old wrong mapping pointed here)
STATUS_NAMES = MENTAL_STATUS_NAMES

# Negotiations locked for ~42 days after contract start (verified vs Papichulo)
TRANSFER_LOCK_DAYS = 42

# Social chat / «Разговор» topic codes from SlotData[17]
DIALOGUE_TOPICS = {
    0: "Спонсоры",
    1: "Спонсоры (улучшение)",
    2: "Трансферы / инвестиции",
    7: "Подготовка / форма",
    9: "Контракт",
    10: "Отпуск",
    14: "Давление / турниры",
    15: "Благополучие игроков",
    16: "Физио / здоровье",
    17: "Травма в составе",
    20: "Болезнь",
    21: "Травма",
    24: "Игровое время",
}


def load_mpack(path: Path) -> Any:
    with open(path, "rb") as f:
        return msgpack.unpack(f, raw=False, strict_map_key=False)


def _extract_latest_number(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list) and value:
        return _extract_latest_number(value[-1])
    return None


def list_slots(save_root: Path = DEFAULT_SAVE_ROOT) -> dict[str, list]:
    metas_path = save_root / "SlotMetas.mpack"
    if not metas_path.exists():
        return {}
    raw = load_mpack(metas_path)
    if isinstance(raw, dict):
        return {str(k): v for k, v in raw.items() if isinstance(v, list)}
    return {}


def describe_slots(save_root: Path = DEFAULT_SAVE_ROOT) -> list[dict]:
    """Список сейвов для UI: id, команда, менеджер, дата, mtime."""
    metas = list_slots(save_root)
    rows: list[dict] = []
    seen: set[str] = set()

    def add_row(slot_id: str, meta: list | None = None) -> None:
        if slot_id in seen:
            return
        slot_dir = save_root / slot_id
        slot_data = slot_dir / "SlotData.mpack"
        if not slot_data.exists():
            return
        seen.add(slot_id)
        meta = meta if meta is not None else metas.get(slot_id, [])
        manager = str(meta[1]) if len(meta) > 1 and meta[1] else ""
        team = str(meta[6]) if len(meta) > 6 and meta[6] else ""
        date = None
        if len(meta) > 10 and meta[10] is not None and hasattr(meta[10], "seconds"):
            try:
                date = datetime.fromtimestamp(meta[10].seconds, tz=timezone.utc).isoformat()
            except (OSError, OverflowError, ValueError):
                date = None
        mtime = slot_data.stat().st_mtime
        rows.append(
            {
                "id": slot_id,
                "manager": manager,
                "team": team,
                "date": date,
                "mtime": mtime,
                "label": _slot_label(slot_id, team, manager, date),
            }
        )

    for slot_id, meta in metas.items():
        add_row(str(slot_id), meta if isinstance(meta, list) else None)

    # Also pick up folders that exist but are missing from metas
    if save_root.exists():
        for child in save_root.iterdir():
            if child.is_dir() and (child / "SlotData.mpack").exists():
                add_row(child.name)

    rows.sort(key=lambda r: r["mtime"], reverse=True)
    return rows


def _slot_label(slot_id: str, team: str, manager: str, date: str | None) -> str:
    date_short = date[:10] if date and len(date) >= 10 else "?"
    bits = [slot_id]
    if team:
        bits.append(team)
    if manager:
        bits.append(manager)
    bits.append(date_short)
    return " · ".join(bits)


def resolve_slot_dir(save_root: Path, slot_id: Optional[str] = None) -> Path:
    if slot_id:
        slot_dir = save_root / str(slot_id)
        if slot_dir.exists() and (slot_dir / "SlotData.mpack").exists():
            return slot_dir
        raise FileNotFoundError(f"Слот сохранения не найден: {slot_id}")

    described = describe_slots(save_root)
    if described:
        return save_root / described[0]["id"]

    raise FileNotFoundError(f"Сохранения не найдены в {save_root}")


class SaveGame:
    def __init__(self, slot_dir: Path):
        self.slot_dir = slot_dir
        self.slot_id = slot_dir.name
        self._slot_data: Optional[list] = None
        self._metas: Optional[list] = None
        self._map_results_cache: Optional[list[MapResult]] = None
        self._map_cache_mtime: float = -1.0
        self._transfer_lock_cache: Optional[dict[str, datetime]] = None
        self._team_lineup_cache: Optional[tuple[set[str], set[str]]] = None
        self._dialogue_text_index: Optional[dict[str, str]] = None
        self._transfer_offers_cache: Optional[list[TransferOffer]] = None
        self._sponsors_cache: Optional[list[SponsorProfile]] = None

    @classmethod
    def load(cls, save_root: Path = DEFAULT_SAVE_ROOT, slot_id: Optional[str] = None) -> "SaveGame":
        return cls(resolve_slot_dir(save_root, slot_id))

    @property
    def slot_data(self) -> list:
        if self._slot_data is None:
            self._slot_data = load_mpack(self.slot_dir / "SlotData.mpack")
        return self._slot_data

    @property
    def meta(self) -> list:
        if self._metas is None:
            metas = list_slots(self.slot_dir.parent)
            self._metas = metas.get(self.slot_id, [])
        return self._metas

    @property
    def display_team(self) -> str:
        if len(self.meta) > 6 and self.meta[6]:
            return str(self.meta[6])
        return self.team_tag

    @property
    def team_tag(self) -> str:
        display = self.display_team
        for record in self.slot_data[10]:
            if not isinstance(record, list) or not record:
                continue
            tag = str(record[0])
            names = {str(x) for x in record[:4] if isinstance(x, str)}
            if display in names or tag == display:
                return tag
        # Фолбэк: ищем команду менеджера по тегу из метаданных Generated/*
        if len(self.meta) > 7:
            generated = str(self.meta[7])
            for record in self.slot_data[10]:
                if isinstance(record, list) and len(record) > 8 and record[8] == 0:
                    if generated and generated in str(record):
                        return str(record[0])
        return "Unknown"

    @property
    def manager_name(self) -> str:
        if len(self.meta) > 1:
            return str(self.meta[1])
        return "Manager"

    @property
    def current_date(self) -> Optional[datetime]:
        if len(self.meta) > 10 and self.meta[10] is not None and hasattr(self.meta[10], "seconds"):
            return datetime.fromtimestamp(self.meta[10].seconds, tz=timezone.utc)
        return None

    @property
    def budget(self) -> int:
        snap = self.get_budget_snapshot()
        return snap.cash

    def _team_starting_capital(self) -> int:
        """Сумма стартовых бюджетов команды (поля 9–12 в SlotData[10])."""
        tag = self.team_tag
        for record in self.slot_data[10]:
            if not isinstance(record, list) or not record or record[0] != tag:
                continue
            total = 0
            for idx in (9, 10, 11, 12):
                if idx < len(record) and record[idx] is not None:
                    try:
                        total += int(record[idx] or 0)
                    except (TypeError, ValueError):
                        pass
            return total
        return 0

    def get_budget_snapshot(self) -> BudgetSnapshot:
        """Баланс как в UI «Финансы»: старт + ledger; slot25[0..4] = категории расходов."""
        block = self.slot_data[25] if len(self.slot_data) > 25 else None
        exp_sal = exp_other = exp_mkt = exp_ops = exp_tr = 0
        ledger: list = []
        if isinstance(block, list) and block:
            try:
                # UI pie: Зарплаты / (пусто) / Маркетинг / Операц. / Трансферы
                exp_sal = int(block[0] or 0)
                exp_other = int(block[1] or 0) if len(block) > 1 else 0
                exp_mkt = int(block[2] or 0) if len(block) > 2 else 0
                exp_ops = int(block[3] or 0) if len(block) > 3 else 0
                exp_tr = int(block[4] or 0) if len(block) > 4 else 0
            except (TypeError, ValueError):
                pass
            if len(block) > 5 and isinstance(block[5], list):
                ledger = block[5]

        total_income = 0
        total_expense = 0
        month_income = 0
        month_expense = 0
        recent_income = 0
        recent_expense = 0
        cur = self.current_date
        for row in ledger:
            if not isinstance(row, list) or len(row) < 6:
                continue
            try:
                amount = int(row[5] or 0)
            except (TypeError, ValueError):
                continue
            if amount > 0:
                total_income += amount
            else:
                total_expense += abs(amount)

            ts = row[2] if len(row) > 2 else None
            row_dt = None
            if ts is not None and hasattr(ts, "seconds"):
                try:
                    row_dt = datetime.fromtimestamp(ts.seconds, tz=timezone.utc)
                except (OSError, OverflowError, ValueError):
                    row_dt = None
            if cur and row_dt and row_dt.year == cur.year and row_dt.month == cur.month:
                if amount > 0:
                    month_income += amount
                else:
                    month_expense += abs(amount)

        # «Недавние» = последние ~40 проводок
        for row in ledger[-40:]:
            if not isinstance(row, list) or len(row) < 6:
                continue
            try:
                amount = int(row[5] or 0)
            except (TypeError, ValueError):
                continue
            if amount > 0:
                recent_income += amount
            else:
                recent_expense += abs(amount)

        starting = self._team_starting_capital()
        cash = starting + total_income - total_expense

        monthly = sum(max(0, p.salary) for p in self.get_roster())
        monthly += sum(max(0, st.salary) for st in self.get_staff(team_only=True))

        return BudgetSnapshot(
            cash=cash,
            total_income=total_income,
            total_expense=total_expense,
            expense_salaries=exp_sal,
            expense_other=exp_other,
            expense_marketing=exp_mkt,
            expense_operating=exp_ops,
            expense_transfers=exp_tr,
            monthly_salaries=monthly,
            month_income=month_income,
            month_expense=month_expense,
            recent_income=recent_income,
            recent_expense=recent_expense,
            starting_capital=starting,
        )

    def iter_player_records(self) -> list[list]:
        return [p for p in self.slot_data[9] if isinstance(p, list) and p]

    def _team_lineups(self) -> tuple[set[str], set[str]]:
        """Return (starters, extended_roster) for our team."""
        if self._team_lineup_cache is not None:
            return self._team_lineup_cache
        tag = self.team_tag
        starters: set[str] = set()
        extended: set[str] = set()
        for record in self.slot_data[10]:
            if not isinstance(record, list) or not record or record[0] != tag:
                continue
            if len(record) > 14 and isinstance(record[14], list):
                starters = {str(x) for x in record[14] if x}
            if len(record) > 15 and isinstance(record[15], list):
                extended = {str(x) for x in record[15] if x}
            break
        if not extended:
            extended = set(starters)
        self._team_lineup_cache = (starters, extended)
        return self._team_lineup_cache

    def get_roster(self) -> list[PlayerProfile]:
        tag = self.team_tag
        roster: list[PlayerProfile] = []
        for record in self.iter_player_records():
            if len(record) > 6 and record[6] == tag:
                roster.append(self._parse_player_record(record))
        return roster

    def get_starters(self) -> list[PlayerProfile]:
        starters, _ = self._team_lineups()
        return [p for p in self.get_roster() if p.nick in starters] or self.get_roster()[:5]

    def get_bench(self) -> list[PlayerProfile]:
        starters, extended = self._team_lineups()
        roster = self.get_roster()
        bench = [p for p in roster if p.nick not in starters]
        if not bench and extended:
            bench = [p for p in roster if p.nick in extended and p.nick not in starters]
        return bench

    @staticmethod
    def _ts_to_dt(value: Any) -> Optional[datetime]:
        if value is not None and hasattr(value, "seconds"):
            sec = int(value.seconds)
            if 0 < sec < 4_000_000_000:
                return datetime.fromtimestamp(sec, tz=timezone.utc)
        return None

    def _contract_salary(self, record: list) -> int:
        if len(record) > 11 and isinstance(record[11], list):
            block = record[11]
            # Prefer salary history latest value
            if len(block) > 7 and isinstance(block[7], list) and block[7]:
                hist = block[7][0] if isinstance(block[7][0], list) else block[7]
                latest = _extract_latest_number(hist)
                if latest is not None and latest > 0:
                    return int(latest)
            # Fallback: last offer salary
            if len(block) > 5 and isinstance(block[5], list) and block[5]:
                offer = block[5][-1]
                if isinstance(offer, list) and len(offer) > 7 and offer[7]:
                    try:
                        return int(offer[7])
                    except (TypeError, ValueError):
                        pass
        if len(record) > 27 and record[27]:
            try:
                return int(record[27])
            except (TypeError, ValueError):
                pass
        return 0

    def _parse_player_record(self, record: list) -> PlayerProfile:
        # record[14][0] = PlayerAttributes history (Skill..Endurance), not map ratings
        map_skills: dict[int, float] = {}
        language_skill = 0.0
        if len(record) > 14 and isinstance(record[14], list) and record[14]:
            block = record[14][0]
            if isinstance(block, dict):
                for key, val in block.items():
                    if not isinstance(key, int) or not isinstance(val, list) or not val:
                        continue
                    latest = _extract_latest_number(val[-1] if val else None)
                    if latest is not None:
                        map_skills[key] = latest
                # Teamwork as chemistry proxy (index 9 in profile order)
                if 9 in map_skills:
                    language_skill = map_skills[9]

        status = 6  # MentalStatusType.Calm
        if len(record) > 12 and isinstance(record[12], list) and record[12]:
            try:
                status = int(record[12][0])
            except (TypeError, ValueError):
                status = 6

        physical_status = 4  # PhysicalStatusType.Active
        if len(record) > 13 and isinstance(record[13], list) and record[13]:
            try:
                physical_status = int(record[13][0])
            except (TypeError, ValueError):
                physical_status = 4

        # record[30] is not UI morale (often 0); derive from MentalStatusType
        morale = MENTAL_STATUS_PERCENT.get(status, 70)

        contract_start = None
        contract_end = None
        transfer_unlock = None
        transfer_locked = False
        nick = str(record[0])
        uid = nick
        # Rare generated players: [0]=uuid, [1]=nick
        if len(nick) == 36 and "-" in nick and len(record) > 1 and record[1]:
            maybe = str(record[1])
            if maybe and len(maybe) < 40 and "Generated/" not in maybe:
                nick = maybe
                uid = str(record[0])
        if len(record) > 11 and isinstance(record[11], list) and record[11]:
            contract_start = self._ts_to_dt(record[11][1] if len(record[11]) > 1 else None)
            contract_end = self._ts_to_dt(record[11][2] if len(record[11]) > 2 else None)

        # Real lock source: SlotData[32] + recent completed deals (not contract_start+42)
        lock_map = self._transfer_lock_map()
        if nick in lock_map:
            transfer_unlock = lock_map[nick]
        elif contract_start:
            # Fallback only when no market lock table entry
            transfer_unlock = contract_start + timedelta(days=TRANSFER_LOCK_DAYS)

        cur = self.current_date
        if cur and transfer_unlock and transfer_unlock > cur:
            transfer_locked = True
            if self.has_active_buy_offer(nick):
                transfer_locked = False

        starters, extended = self._team_lineups()
        is_starter = nick in starters
        is_bench = (nick in extended and not is_starter) or (
            not starters and False
        )
        # Any roster player not in starting five is bench/reserve
        team = str(record[6]) if len(record) > 6 and record[6] else None
        if team == self.team_tag and starters and nick not in starters:
            is_bench = True

        age = 0
        birth = self._ts_to_dt(record[10] if len(record) > 10 else None)
        if birth and self.current_date:
            age = max(0, self.current_date.year - birth.year)

        market_value = 0
        if len(record) > 49 and record[49] is not None:
            try:
                mv = int(record[49])
                market_value = mv if mv > 0 else 0
            except (TypeError, ValueError):
                market_value = 0

        return PlayerProfile(
            nick=nick,
            team=team,
            first_name=str(record[2]) if len(record) > 2 and record[2] else "",
            last_name=str(record[3]) if len(record) > 3 and record[3] else "",
            country=str(record[5]) if len(record) > 5 and record[5] else "",
            overall=float(record[9]) if len(record) > 9 and record[9] is not None else 0.0,
            role=int(record[18]) if len(record) > 18 and record[18] is not None else -1,
            secondary_role=(
                int(record[19])
                if len(record) > 19 and record[19] is not None
                else -1
            ),
            is_igl=bool(record[23]) if len(record) > 23 else False,
            skill=float(record[22]) if len(record) > 22 and record[22] is not None else 0.0,
            salary=self._contract_salary(record),
            morale=morale,
            market_value=market_value,
            potential=int(record[50]) if len(record) > 50 and isinstance(record[50], (int, float)) and record[50] > 0 else 0,
            map_skills=map_skills,
            language_skill=language_skill,
            status=status,
            status_name=MENTAL_STATUS_NAMES.get(status, f"Ментал #{status}"),
            physical_status=physical_status,
            physical_status_name=PHYSICAL_STATUS_NAMES.get(
                physical_status, f"Физика #{physical_status}"
            ),
            is_starter=is_starter,
            is_bench=is_bench,
            contract_start=self._ts_to_dt(
                record[11][0] if isinstance(record[11], list) and record[11] else None
            )
            if len(record) > 11
            else None,
            contract_end=self._ts_to_dt(
                record[11][2] if isinstance(record[11], list) and len(record[11]) > 2 else None
            )
            if len(record) > 11
            else None,
            transfer_unlock=transfer_unlock,
            transfer_locked=transfer_locked,
            age=age,
            uid=uid,
            retired=bool(record[43]) if len(record) > 43 and record[43] is not None else False,
        )

    def has_active_buy_offer(self, nick: str) -> bool:
        """True if we (or anyone) already have an active transfer offer for this nick/uid."""
        needle = str(nick)
        for offer in self.get_transfer_offers():
            if not offer.is_active:
                continue
            if offer.player_nick == needle:
                return True
        return False

    def calendar_transfer_lock(self, player: PlayerProfile) -> bool:
        """Raw calendar lock ignoring active offers (for soft warnings)."""
        unlock = player.transfer_unlock
        if unlock is None:
            unlock = self._transfer_lock_map().get(player.nick)
        if not unlock or not self.current_date:
            return False
        return unlock > self.current_date

    def _transfer_lock_map(self) -> dict[str, datetime]:
        """Nick → unlock date from SlotData[32] and recent SlotData[5] deals."""
        if self._transfer_lock_cache is not None:
            return self._transfer_lock_cache

        locks: dict[str, datetime] = {}
        block = self.slot_data[32] if len(self.slot_data) > 32 else None
        if isinstance(block, list):
            for row in block:
                if not isinstance(row, list) or len(row) < 2:
                    continue
                nick = str(row[0] or "")
                dt = self._ts_to_dt(row[1])
                if nick and dt:
                    locks[nick] = dt

        deals = self.slot_data[5] if len(self.slot_data) > 5 else []
        if isinstance(deals, list):
            for entry in deals:
                if not isinstance(entry, list) or len(entry) < 4:
                    continue
                nick = str(entry[3] or "")
                deal_dt = self._ts_to_dt(entry[0] if entry else None)
                if not nick or not deal_dt:
                    continue
                unlock = deal_dt + timedelta(days=TRANSFER_LOCK_DAYS)
                prev = locks.get(nick)
                if prev is None or unlock > prev:
                    locks[nick] = unlock

        self._transfer_lock_cache = locks
        return locks

    def get_completed_transfers(self) -> list[TransferListing]:
        """Completed deals from SlotData[5] (news digest), NOT the live market."""
        listings: list[TransferListing] = []
        for entry in self.slot_data[5] if len(self.slot_data) > 5 else []:
            if not isinstance(entry, list) or len(entry) < 9:
                continue
            listings.append(
                TransferListing(
                    nick=str(entry[3]),
                    from_team=str(entry[5]) if entry[5] else "?",
                    price=int(entry[7]) if entry[7] is not None else 0,
                    salary=int(entry[8]) if entry[8] is not None else 0,
                    age=int(entry[2]) if entry[2] is not None else 0,
                )
            )
        return listings

    def iter_free_agents(
        self,
        *,
        min_skill: float = 0.0,
        tech_role: str | None = None,
        include_locked: bool = False,
        limit: int = 200,
    ) -> list[PlayerProfile]:
        """Free agents (no club), optionally filtered by technical role."""
        scored: list[tuple[float, PlayerProfile]] = []
        for record in self.iter_player_records():
            if not isinstance(record, list) or len(record) < 23:
                continue
            team = record[6] if len(record) > 6 else None
            if team not in (None, ""):
                continue
            try:
                skill = float(record[22] or 0)
            except (TypeError, ValueError):
                skill = 0.0
            if skill < min_skill:
                continue
            player = self._parse_player_record(record)
            if player.retired:
                continue
            if not include_locked and (
                player.transfer_locked or self.calendar_transfer_lock(player)
            ):
                continue
            if tech_role and not player.covers_tech_role(tech_role):
                continue
            scored.append((skill, player))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [p for _, p in scored[:limit]]

    def get_transfer_listings(
        self,
        *,
        min_skill: float = 70.0,
        limit: int = 80,
        tech_role: str | None = None,
    ) -> list[TransferListing]:
        """Live buy market ≈ free agents (no club). Completed deals are separate."""
        players = self.iter_free_agents(
            min_skill=min_skill,
            tech_role=tech_role,
            include_locked=False,
            limit=limit,
        )
        out: list[TransferListing] = []
        for player in players:
            fee = self.suggest_buy_fee(player) or max(3000, int(player.skill * 150))
            out.append(
                TransferListing(
                    nick=player.nick,
                    from_team="Свободный агент",
                    price=fee,
                    salary=max(0, player.salary),
                    age=player.age,
                )
            )
        return out

    def transfer_spend_budget(self) -> dict:
        """How much cash is safe to spend on transfers given FOT runway."""
        snap = self.get_budget_snapshot()
        monthly = max(1, snap.monthly_salaries)
        runway = snap.cash / monthly
        # Keep ~3 months payroll as reserve; more if runway already tight
        reserve_months = 4.0 if runway < 6 else 3.0
        reserve = int(monthly * reserve_months)
        available = max(0, snap.cash - reserve)
        if runway < 3:
            mode = "freeze"
            available = 0
        elif runway < 6:
            mode = "careful"
            available = min(available, snap.cash // 5)
        elif runway < 10:
            mode = "normal"
        else:
            mode = "aggressive"
            available = max(available, snap.cash // 4)
        return {
            "cash": snap.cash,
            "monthly_salaries": snap.monthly_salaries,
            "runway_months": round(runway, 1),
            "reserve": reserve,
            "available": int(available),
            "mode": mode,
        }

    def get_player_by_nick(self, nick: str) -> Optional[PlayerProfile]:
        needle = str(nick or "")
        if not needle:
            return None
        for record in self.iter_player_records():
            if not record:
                continue
            if record[0] == needle:
                return self._parse_player_record(record)
            # uuid-keyed record: nick in [1]
            if (
                len(record) > 1
                and str(record[1]) == needle
                and isinstance(record[0], str)
                and len(str(record[0])) == 36
            ):
                return self._parse_player_record(record)
        return None

    def get_player_by_uid(self, uid: str) -> Optional[PlayerProfile]:
        needle = str(uid or "")
        if not needle:
            return None
        for record in self.iter_player_records():
            if record and str(record[0]) == needle:
                return self._parse_player_record(record)
        return None

    def get_player_attr_trend(
        self,
        nick: str,
        attr_key: int = 0,
        points: int = 5,
    ) -> list[float]:
        for record in self.iter_player_records():
            if not record or record[0] != nick:
                continue
            if len(record) <= 14 or not isinstance(record[14], list) or not record[14]:
                return []
            block = record[14][0]
            if not isinstance(block, dict):
                return []
            history = block.get(attr_key)
            if not isinstance(history, list):
                latest = _extract_latest_number(history)
                return [latest] if latest is not None else []
            trend: list[float] = []
            for row in history[-max(1, points):]:
                latest = _extract_latest_number(row)
                if latest is not None:
                    trend.append(latest)
            return trend
        return []

    def get_player_match_form(self, nick: str, last_n: int = 5) -> dict:
        samples: list[dict] = []
        for result in self.iter_map_results():
            stat = next((p for p in result.players if p.nick == nick), None)
            if not stat:
                continue
            samples.append(
                {
                    "map_id": result.map_id,
                    "map": result.map_name,
                    "date": result.date.isoformat() if result.date else None,
                    "adr": round(stat.adr, 1),
                    "rating": round(stat.rating, 2),
                }
            )
        if last_n > 0:
            samples = samples[-last_n:]
        n = len(samples)
        if not samples:
            return {
                "avg_adr": 0.0,
                "avg_rating": 0.0,
                "n": 0,
                "trend": "unknown",
                "maps": [],
            }

        avg_adr = sum(m["adr"] for m in samples) / n
        avg_rating = sum(m["rating"] for m in samples) / n
        trend = "unknown"
        metric = "rating" if any(m["rating"] > 0 for m in samples) else "adr"
        if n >= 4:
            half = n // 2
            prev = samples[:half]
            recent = samples[half:]
            prev_value = sum(m[metric] for m in prev) / len(prev)
            recent_value = sum(m[metric] for m in recent) / len(recent)
            delta = recent_value - prev_value
            threshold = 0.03 if metric == "rating" else 3.0
            if abs(delta) < threshold:
                trend = "flat"
            elif delta > 0:
                trend = "up"
            else:
                trend = "down"
        elif n >= 2:
            delta = samples[-1][metric] - samples[0][metric]
            threshold = 0.03 if metric == "rating" else 3.0
            if abs(delta) < threshold:
                trend = "flat"
            elif delta > 0:
                trend = "up"
            else:
                trend = "down"

        return {
            "avg_adr": round(avg_adr, 1),
            "avg_rating": round(avg_rating, 2),
            "n": n,
            "trend": trend,
            "maps": samples,
        }

    def iter_map_results(self) -> list[MapResult]:
        pattern_dir = self.slot_dir / "MapOverallRecord"
        mtime = 0.0
        if pattern_dir.exists():
            for file_path in pattern_dir.glob("MapStats_*.mpack"):
                mtime = max(mtime, file_path.stat().st_mtime)

        if self._map_results_cache is not None and mtime <= self._map_cache_mtime:
            return self._map_results_cache

        results: list[MapResult] = []
        pattern = str(pattern_dir / "MapStats_*.mpack")
        for file_path in glob(pattern):
            data = load_mpack(Path(file_path))
            if not isinstance(data, dict):
                continue
            for map_id, record in data.items():
                parsed = self._parse_map_record(map_id, record)
                if parsed:
                    results.append(parsed)
        results.sort(key=lambda r: r.date or datetime.min.replace(tzinfo=timezone.utc))
        self._map_results_cache = results
        self._map_cache_mtime = mtime
        return results

    def _parse_map_record(self, map_id: str, record: list) -> Optional[MapResult]:
        if not isinstance(record, list) or len(record) < 3:
            return None
        teams_data = record[2]
        if not isinstance(teams_data, dict):
            return None

        tag = self.team_tag
        if tag not in teams_data:
            return None

        my_data = teams_data[tag]
        if not isinstance(my_data, list) or len(my_data) < 4:
            return None

        opponents = [name for name in teams_data if name != tag]
        if not opponents:
            return None

        opp_name = opponents[0]
        opp_data = teams_data[opp_name]
        rounds_won = int(my_data[1]) if len(my_data) > 1 else 0
        rounds_lost = int(opp_data[1]) if isinstance(opp_data, list) and len(opp_data) > 1 else 0
        # Индекс [0] — не флаг победы. Сравниваем раунды.
        won = rounds_won > rounds_lost

        players: list[MapPlayerStats] = []
        player_dict = my_data[3] if len(my_data) > 3 and isinstance(my_data[3], dict) else {}
        for nick, pdata in player_dict.items():
            if isinstance(pdata, list):
                players.append(self._parse_map_player(str(nick), pdata))

        ts = record[5] if len(record) > 5 else None
        date = None
        if ts is not None and hasattr(ts, "seconds"):
            date = datetime.fromtimestamp(ts.seconds, tz=timezone.utc)

        map_index = int(record[1]) if len(record) > 1 and record[1] is not None else -1
        map_name = MAP_NAMES.get(map_index, f"Карта #{map_index}")

        return MapResult(
            map_id=str(map_id),
            date=date,
            map_name=map_name,
            map_index=map_index,
            won=won,
            rounds_won=rounds_won,
            rounds_lost=rounds_lost,
            opponent=opp_name,
            players=players,
        )

    @staticmethod
    def _parse_map_player(nick: str, pdata: list) -> MapPlayerStats:
        rounds = 1
        rating = 0.0
        if len(pdata) > 10 and isinstance(pdata[10], list) and len(pdata[10]) > 1:
            rating = float(pdata[10][0])
            rounds = int(pdata[10][1]) or 1

        kills = int(pdata[14]) if len(pdata) > 14 else 0
        deaths = int(pdata[15]) if len(pdata) > 15 else 0
        assists = int(pdata[16]) if len(pdata) > 16 else 0
        damage = int(pdata[18]) if len(pdata) > 18 else 0
        adr = damage / rounds if rounds else 0.0

        return MapPlayerStats(
            nick=nick,
            rating=rating,
            kills=kills,
            deaths=deaths,
            assists=assists,
            adr=adr,
            rounds=rounds,
        )

    def _dialogue_choice_index(self) -> dict[str, str]:
        if self._dialogue_text_index is not None:
            return self._dialogue_text_index
        index: dict[str, str] = {}

        def walk(obj: Any) -> None:
            if isinstance(obj, list):
                if (
                    len(obj) >= 2
                    and isinstance(obj[0], str)
                    and len(obj[0]) >= 30
                    and isinstance(obj[1], str)
                    and obj[1].strip()
                ):
                    index[obj[0]] = obj[1].strip()
                for item in obj:
                    walk(item)
            elif isinstance(obj, dict):
                for val in obj.values():
                    walk(val)

        if len(self.slot_data) > 0:
            walk(self.slot_data[0])
        self._dialogue_text_index = index
        return index

    def _resolve_dialogue_person(self, key: str, kind: int) -> str:
        if kind == 1:
            player = self.get_player_by_nick(key)
            return player.nick if player else key
        staff = self.get_staff_by_uid(key)
        if staff:
            return staff.display_name
        return key[:12]

    def get_dialogues(self, *, pending_only: bool = False) -> list[DialogueMessage]:
        """Parse social chat / «Разговор» threads from SlotData[17]."""
        if len(self.slot_data) <= 17 or not isinstance(self.slot_data[17], list):
            return []

        choice_index = self._dialogue_choice_index()
        messages: list[DialogueMessage] = []

        for thread in self.slot_data[17]:
            if not isinstance(thread, list) or len(thread) < 3:
                continue
            person_key = str(thread[0])
            try:
                kind = int(thread[1] or 0)
            except (TypeError, ValueError):
                kind = 0
            payload = thread[2]
            if not isinstance(payload, list) or not payload:
                continue

            person_name = self._resolve_dialogue_person(person_key, kind)
            # thread[3] True ≈ закрыт/архив, False ≈ открытый диалог
            thread_open = not bool(thread[3]) if len(thread) > 3 else True

            for node in payload:
                if not isinstance(node, list) or len(node) < 4:
                    continue
                try:
                    scenario_id = int(node[0] or 0)
                except (TypeError, ValueError):
                    scenario_id = 0
                dlg = node[1]
                if not isinstance(dlg, list) or len(dlg) < 2:
                    continue
                text = str(dlg[1] or "").strip()
                if not text:
                    continue
                choice_ids = dlg[2] if len(dlg) > 2 and isinstance(dlg[2], list) else []
                try:
                    topic = int(dlg[4]) if len(dlg) > 4 and dlg[4] is not None else -1
                except (TypeError, ValueError):
                    topic = -1
                needs_reply = bool(dlg[5]) if len(dlg) > 5 else False
                answered = bool(node[2]) if len(node) > 2 else False
                date = self._ts_to_dt(node[3] if len(node) > 3 else None)

                choices = [
                    DialogueChoice(
                        uid=str(cid),
                        text=choice_index.get(str(cid), "Вариант ответа"),
                    )
                    for cid in choice_ids
                    if isinstance(cid, str)
                ]

                # Pending = open thread, last question still waiting for our reply
                is_pending = (
                    thread_open
                    and needs_reply
                    and bool(choices)
                    and not answered
                )
                if pending_only and not is_pending:
                    continue

                messages.append(
                    DialogueMessage(
                        person_key=person_key,
                        person_name=person_name,
                        person_kind=kind,
                        topic=topic,
                        topic_name=DIALOGUE_TOPICS.get(topic, f"Тема #{topic}"),
                        text=text,
                        date=date,
                        needs_reply=is_pending,
                        choices=choices,
                        scenario_id=scenario_id,
                        answered=answered,
                    )
                )

        messages.sort(key=lambda m: m.date or datetime.min.replace(tzinfo=timezone.utc))
        return messages

    def get_pending_dialogues(
        self, *, include_acked: bool = False
    ) -> list[DialogueMessage]:
        """Open social-chat prompts waiting for your reply (latest node per person).

        If include_acked=False (default), locally acknowledged replies are hidden
        until the save catches up and clears the node.
        """
        if len(self.slot_data) <= 17 or not isinstance(self.slot_data[17], list):
            return []

        from .memory import is_chat_acked, prune_stale_acks

        if not include_acked:
            prune_stale_acks(self)

        choice_index = self._dialogue_choice_index()
        latest: list[DialogueMessage] = []

        for thread in self.slot_data[17]:
            if not isinstance(thread, list) or len(thread) < 3:
                continue
            person_key = str(thread[0])
            try:
                kind = int(thread[1] or 0)
            except (TypeError, ValueError):
                kind = 0
            payload = thread[2]
            if not isinstance(payload, list) or not payload:
                continue
            thread_open = not bool(thread[3]) if len(thread) > 3 else True
            if not thread_open:
                continue

            node = payload[-1]
            if not isinstance(node, list) or len(node) < 4:
                continue
            dlg = node[1]
            if not isinstance(dlg, list) or len(dlg) < 2:
                continue
            needs_reply = bool(dlg[5]) if len(dlg) > 5 else False
            answered = bool(node[2]) if len(node) > 2 else False
            choice_ids = dlg[2] if len(dlg) > 2 and isinstance(dlg[2], list) else []
            if not (needs_reply and choice_ids and not answered):
                continue

            try:
                scenario_id = int(node[0] or 0)
            except (TypeError, ValueError):
                scenario_id = 0

            if not include_acked and is_chat_acked(
                self.slot_id, person_key, scenario_id
            ):
                continue

            try:
                topic = int(dlg[4]) if len(dlg) > 4 and dlg[4] is not None else -1
            except (TypeError, ValueError):
                topic = -1

            latest.append(
                DialogueMessage(
                    person_key=person_key,
                    person_name=self._resolve_dialogue_person(person_key, kind),
                    person_kind=kind,
                    topic=topic,
                    topic_name=DIALOGUE_TOPICS.get(topic, f"Тема #{topic}"),
                    text=str(dlg[1] or "").strip(),
                    date=self._ts_to_dt(node[3] if len(node) > 3 else None),
                    needs_reply=True,
                    choices=[
                        DialogueChoice(
                            uid=str(cid),
                            text=choice_index.get(str(cid), "Вариант ответа"),
                        )
                        for cid in choice_ids
                        if isinstance(cid, str)
                    ],
                    scenario_id=scenario_id,
                    answered=False,
                )
            )

        latest.sort(
            key=lambda m: m.date or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        return latest

    def get_emails(self) -> list[EmailMessage]:
        emails: list[EmailMessage] = []
        for entry in self.slot_data[1]:
            if not isinstance(entry, list) or len(entry) < 4:
                continue
            subject = str(entry[3]) if entry[3] else ""
            body = str(entry[5] or "") + "\n" + str(entry[6] or "")
            ts = entry[2] if len(entry) > 2 else None
            date = None
            if ts is not None and hasattr(ts, "seconds"):
                date = datetime.fromtimestamp(ts.seconds, tz=timezone.utc)

            attach_type = -1
            player_nicks: list[str] = []
            offer_uuids: list[str] = []
            if len(entry) > 1 and isinstance(entry[1], list) and entry[1]:
                attach = entry[1]
                attach_type = int(attach[0]) if attach else -1
                payload = attach[1] if len(attach) > 1 else []
                if attach_type == 9 and isinstance(payload, list) and payload:
                    inner = payload[0]
                    if isinstance(inner, list):
                        player_nicks = [str(x) for x in inner]
                elif attach_type == 5 and isinstance(payload, list) and payload:
                    # Digest: [[uuid, uuid, ...]] → SlotData[5] completed deals
                    inner = payload[0] if isinstance(payload[0], list) else payload
                    if isinstance(inner, list):
                        offer_uuids = [str(x) for x in inner if isinstance(x, str)]
                elif attach_type in (0, 4) and isinstance(payload, list):
                    offer_uuids = [str(x) for x in payload if isinstance(x, str)]

            is_read = bool(entry[8]) if len(entry) > 8 else True
            body_low = body.lower()
            tag = (self.team_tag or "").lower()
            is_outgoing = False
            if tag:
                if f"от имени {tag}" in body_low:
                    is_outgoing = True
                elif "рады направить вам официальное предложение" in body_low:
                    is_outgoing = True
            emails.append(
                EmailMessage(
                    subject=subject,
                    body=body,
                    date=date,
                    attach_type=attach_type,
                    player_nicks=player_nicks,
                    offer_uuids=offer_uuids,
                    is_read=is_read,
                    is_outgoing=is_outgoing,
                )
            )
        return emails

    def _parse_transfer_offer_row(self, entry: list) -> TransferOffer | None:
        if not isinstance(entry, list) or len(entry) < 16:
            return None
        nick = str(entry[3] or "")
        if not nick:
            return None
        expires = None
        if entry[1] is not None and hasattr(entry[1], "seconds"):
            try:
                expires = datetime.fromtimestamp(entry[1].seconds, tz=timezone.utc)
            except (OSError, OverflowError, ValueError):
                expires = None
        player_willing = True
        counter_fee = 0
        if len(entry) > 25:
            player_willing = not bool(entry[25]) if entry[25] is not None else True
        if len(entry) > 22 and entry[22] is True:
            player_willing = False
        if len(entry) > 24 and entry[24]:
            try:
                counter_fee = int(entry[24])
            except (TypeError, ValueError):
                counter_fee = 0
        return TransferOffer(
            player_nick=nick,
            buyer_team=str(entry[5]) if entry[5] else "?",
            seller_team=str(entry[6]) if entry[6] else "?",
            fee=int(entry[7]) if entry[7] is not None else 0,
            salary=int(entry[8]) if entry[8] is not None else 0,
            counter_salary=int(entry[9]) if len(entry) > 9 and entry[9] else 0,
            negotiation_round=int(entry[17]) if len(entry) > 17 and entry[17] is not None else 0,
            offer_value=int(entry[18]) if len(entry) > 18 and entry[18] is not None else 0,
            is_active=bool(entry[11]) if len(entry) > 11 else False,
            email_uuid=str(entry[15]) if len(entry) > 15 else "",
            expires=expires,
            player_willing=player_willing,
            counter_fee=counter_fee,
        )

    def get_transfer_offers(self) -> list[TransferOffer]:
        """Live talks: SlotData[4]. Incoming bids often live in SlotData[5] too."""
        if getattr(self, "_transfer_offers_cache", None) is not None:
            return self._transfer_offers_cache
        offers: list[TransferOffer] = []
        seen_uuid: set[str] = set()
        for entry in self.slot_data[4] if len(self.slot_data) > 4 else []:
            parsed = self._parse_transfer_offer_row(entry)
            if not parsed:
                continue
            offers.append(parsed)
            if parsed.email_uuid:
                seen_uuid.add(parsed.email_uuid)
        # SlotData[5] = deals / bids (completed + some live incoming sales)
        for entry in self.slot_data[5] if len(self.slot_data) > 5 else []:
            parsed = self._parse_transfer_offer_row(entry)
            if not parsed:
                continue
            if parsed.email_uuid and parsed.email_uuid in seen_uuid:
                continue
            # Skip staff UUID rows and junk
            nick = parsed.player_nick
            if len(nick) >= 32 and "-" in nick:
                continue
            tag = self.team_tag or ""
            involves_us = parsed.buyer_team == tag or parsed.seller_team == tag
            if not involves_us:
                continue
            # Prefer live bids; keep inactive only if seller is us (incoming purchase of our player)
            if not parsed.is_active and parsed.seller_team != tag:
                continue
            offers.append(parsed)
            if parsed.email_uuid:
                seen_uuid.add(parsed.email_uuid)
        self._transfer_offers_cache = offers
        return offers

    def iter_recent_team_maps_from_roster(self, limit: int = 12) -> list[dict]:
        """Fallback map history from player records[12] when MapOverallRecord is thin."""
        events: list[tuple[datetime, int, bool]] = []
        for record in self.iter_player_records():
            if not isinstance(record, list) or len(record) < 13:
                continue
            team = record[6] if len(record) > 6 else None
            if team != self.team_tag:
                continue
            hist = record[12]
            if not isinstance(hist, list) or len(hist) < 2:
                continue
            rows = hist[1] if isinstance(hist[1], list) else []
            for row in rows:
                if not isinstance(row, list) or len(row) < 3:
                    continue
                ts = row[0]
                if not hasattr(ts, "seconds"):
                    continue
                try:
                    dt = datetime.fromtimestamp(ts.seconds, tz=timezone.utc)
                    mi = int(row[1])
                    won = bool(row[2])
                except (TypeError, ValueError, OSError, OverflowError):
                    continue
                events.append((dt, mi, won))
        if not events:
            return []
        buckets: dict[tuple[str, int], list[bool]] = {}
        for dt, mi, won in events:
            key = (dt.strftime("%Y-%m-%d %H"), mi)
            buckets.setdefault(key, []).append(won)
        out: list[dict] = []
        for (day_h, mi), votes in buckets.items():
            won = sum(1 for v in votes if v) >= (len(votes) / 2)
            try:
                dt = datetime.strptime(day_h, "%Y-%m-%d %H").replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            out.append(
                {
                    "date": dt,
                    "map_index": mi,
                    "map_name": MAP_NAMES.get(mi, f"Карта #{mi}"),
                    "won": won,
                    "votes": len(votes),
                }
            )
        out.sort(key=lambda r: r["date"])
        return out[-limit:]

    def get_team_standings(self, limit: int = 15) -> list[TeamStanding]:
        rows: list[TeamStanding] = []
        for record in self.slot_data[10]:
            if not isinstance(record, list) or len(record) < 15:
                continue
            try:
                rating = int(record[8] or 0)
            except (TypeError, ValueError):
                rating = 0
            starters = [str(x) for x in record[14]] if isinstance(record[14], list) else []
            try:
                cash = int(record[9] or 0)
            except (TypeError, ValueError):
                cash = 0
            rows.append(
                TeamStanding(
                    tag=str(record[0]),
                    name=str(record[1] or record[0]),
                    country=str(record[3] or ""),
                    rating=rating,
                    cash=cash,
                    starters=starters,
                )
            )
        rows.sort(key=lambda t: t.rating, reverse=True)
        return rows[:limit]

    def team_power(self, tag: str | None = None) -> float:
        """Rough team strength from starter skills."""
        tag = tag or self.team_tag
        starters: list[str] = []
        for record in self.slot_data[10]:
            if isinstance(record, list) and record and record[0] == tag and len(record) > 14:
                starters = [str(x) for x in (record[14] or []) if x]
                break
        if not starters:
            return 0.0
        skills: list[float] = []
        for nick in starters:
            player = self.get_player_by_nick(nick)
            if player:
                skills.append(player.skill)
        return sum(skills) / len(skills) if skills else 0.0

    def suggest_buy_fee(self, player: PlayerProfile) -> int:
        """Suggested fee when we buy a player."""
        base = player.market_value if player.market_value > 0 else max(3000, int(player.skill * 200))
        # Soft calendar lock no longer zeroes fee if talks already open
        if self.calendar_transfer_lock(player) and not self.has_active_buy_offer(player.nick):
            return 0
        # Low morale sellers accept less; high skill costs more
        mult = 1.0
        if player.morale < 30:
            mult -= 0.15
        elif player.morale > 70:
            mult += 0.1
        if player.skill >= 70:
            mult += 0.15
        return max(1000, int(base * mult))

    def suggest_sell_fee(self, player: PlayerProfile, buyer_offer: int = 0) -> int:
        """Suggested ask when selling our player."""
        base = player.market_value if player.market_value > 0 else max(3000, int(player.skill * 180))
        ask = int(base * 1.15)
        if player.morale < 25:
            ask = int(base * 0.95)
        if buyer_offer > 0:
            ask = max(ask, int(buyer_offer * 1.05))
        return max(1000, ask)

    def get_team_map_performance(self) -> dict[int, list[float]]:
        """Средний ADR команды по каждой карте за все матчи."""
        per_map: dict[int, list[float]] = {}
        for result in self.iter_map_results():
            if result.map_index < 0 or not result.players:
                continue
            avg_adr = sum(p.adr for p in result.players) / len(result.players)
            per_map.setdefault(result.map_index, []).append(avg_adr)
        return per_map

    def _our_sponsor_ids(self) -> set[str]:
        tag = self.team_tag
        for record in self.slot_data[10]:
            if not isinstance(record, list) or not record or record[0] != tag:
                continue
            if len(record) > 17 and isinstance(record[17], list):
                return {str(x) for x in record[17] if x}
            break
        return set()

    def get_sponsors(self, *, ours_only: bool = False) -> list[SponsorProfile]:
        """Спонсоры из SlotData[16]; наши ID — team[17]."""
        if self._sponsors_cache is not None:
            sponsors = self._sponsors_cache
            return [s for s in sponsors if s.is_ours] if ours_only else sponsors

        our_ids = self._our_sponsor_ids()
        sponsors: list[SponsorProfile] = []
        catalog = self.slot_data[16] if len(self.slot_data) > 16 else []
        for item in catalog:
            if not isinstance(item, list) or len(item) < 11:
                continue
            sid = str(item[0])
            try:
                prestige = int(item[5] or 0)
            except (TypeError, ValueError):
                prestige = 0
            try:
                stype = int(item[6] or 0)
            except (TypeError, ValueError):
                stype = 0
            try:
                tier_flag = int(item[7] or 0) if item[7] is not None else 0
            except (TypeError, ValueError):
                tier_flag = 0
            available_from = self._ts_to_dt(item[8] if len(item) > 8 else None)
            # Ignore sentinel / epoch junk
            if available_from and available_from.year < 2020:
                available_from = None
            teams = [str(t) for t in item[11]] if isinstance(item[11], list) else []
            deals: list[SponsorDeal] = []
            if isinstance(item[10], list):
                for raw in item[10]:
                    if not isinstance(raw, list) or len(raw) < 2:
                        continue
                    req = raw[0] if isinstance(raw[0], list) else []
                    rew = raw[1] if isinstance(raw[1], list) else []
                    req_type = int(req[0]) if req and isinstance(req[0], int) else -1
                    reward_cash = 0
                    reward_item = ""
                    if rew and rew[0] == 0 and isinstance(rew[1], list) and len(rew[1]) > 1:
                        try:
                            reward_cash = int(rew[1][1] or 0)
                        except (TypeError, ValueError):
                            reward_cash = 0
                    elif rew and rew[0] == 1 and isinstance(rew[1], list) and len(rew[1]) > 1:
                        reward_item = str(rew[1][1] or "")
                    active = bool(raw[2]) if len(raw) > 2 else False
                    if len(raw) > 3 and raw[3]:
                        active = True
                    deals.append(
                        SponsorDeal(
                            req_type=req_type,
                            reward_cash=reward_cash,
                            reward_item=reward_item,
                            active=active,
                            raw_req=req,
                        )
                    )
            sponsors.append(
                SponsorProfile(
                    sid=sid,
                    name=str(item[1] or sid),
                    description=str(item[2] or ""),
                    brand=str(item[3] or item[1] or ""),
                    country=str(item[4] or ""),
                    prestige=prestige,
                    sponsor_type=stype,
                    type_name=SPONSOR_TYPE_NAMES.get(stype, f"Тип #{stype}"),
                    tier_flag=tier_flag,
                    teams=teams,
                    deals=deals,
                    is_ours=sid in our_ids,
                    available_from=available_from,
                )
            )

        self._sponsors_cache = sponsors
        if ours_only:
            return [s for s in sponsors if s.is_ours]
        return sponsors

    def estimate_sponsor_accept_chance(self, sponsor: SponsorProfile) -> int:
        """Эвристика шанса подписать/улучшить спонсора (0–95%)."""
        if not sponsor.is_available(self.current_date):
            return 0
        power = self.team_power()
        roster = self.get_roster()
        avg_pr = (
            sum(p.overall for p in roster) / len(roster) if roster else 20.0
        )
        snap = self.get_budget_snapshot()

        chance = 28.0
        # Prestige of sponsor vs our strength
        if sponsor.prestige <= 1:
            chance += 25
        elif sponsor.prestige == 2:
            chance += 12
        elif sponsor.prestige == 3:
            chance += 0
        else:
            chance -= 18

        if power >= 65:
            chance += 22
        elif power >= 55:
            chance += 12
        elif power >= 45:
            chance += 4
        else:
            chance -= 10

        if avg_pr >= 50:
            chance += 10
        elif avg_pr >= 30:
            chance += 4
        else:
            chance -= 6

        # Already partnered → renew/upgrade easier
        if sponsor.is_ours:
            chance += 18
            if sponsor.active_cash > 0:
                chance += 8

        # Crowded category / many teams already
        n_teams = len(sponsor.teams)
        if not sponsor.is_ours:
            if n_teams >= 4:
                chance -= 15
            elif n_teams >= 2:
                chance -= 8
            elif n_teams == 0:
                chance += 10

        # Cash health
        if snap.monthly_salaries and snap.cash > snap.monthly_salaries * 10:
            chance += 5
        elif snap.monthly_salaries and snap.cash < snap.monthly_salaries * 3:
            chance -= 8

        # One sponsor per category: if we already have this type, harder to add second
        our = [s for s in self.get_sponsors(ours_only=True)]
        same_type = [s for s in our if s.sponsor_type == sponsor.sponsor_type and s.sid != sponsor.sid]
        if same_type and not sponsor.is_ours:
            chance -= 25

        return int(max(5, min(95, round(chance))))

    def get_staff(self, team_only: bool = True) -> list[StaffProfile]:
        tag = self.team_tag
        staff: list[StaffProfile] = []
        for record in self.slot_data[21]:
            if not isinstance(record, list) or len(record) < 19:
                continue
            team = str(record[6]) if record[6] else None
            if team_only and team != tag:
                continue
            skills: dict[int, float] = {}
            if len(record) > 14 and isinstance(record[14], list) and record[14]:
                block = record[14][0]
                if isinstance(block, dict):
                    for key, val in block.items():
                        if not isinstance(key, int):
                            continue
                        latest = _extract_latest_number(val)
                        if latest is not None and latest > 0:
                            skills[key] = latest
            salary = 0
            if isinstance(record[11], list) and len(record[11]) > 7:
                hist = record[11][7]
                if isinstance(hist, list) and hist:
                    row = hist[0] if isinstance(hist[0], list) else hist
                    latest = _extract_latest_number(row)
                    if latest is not None and latest > 0:
                        salary = int(latest)
            if not salary and isinstance(record[11], list) and len(record[11]) > 3:
                try:
                    salary = int(record[11][3] or 0)
                except (TypeError, ValueError):
                    salary = 0
            contract_start = None
            contract_end = None
            transfer_unlock = None
            transfer_locked = False
            if isinstance(record[11], list) and record[11]:
                contract_start = self._ts_to_dt(
                    record[11][1] if len(record[11]) > 1 else None
                )
                contract_end = self._ts_to_dt(
                    record[11][2] if len(record[11]) > 2 else None
                )
            if contract_start:
                transfer_unlock = contract_start + timedelta(days=TRANSFER_LOCK_DAYS)
                if self.current_date and transfer_unlock > self.current_date:
                    transfer_locked = True
            staff.append(
                StaffProfile(
                    uid=str(record[0]),
                    first_name=str(record[2] or ""),
                    last_name=str(record[3] or ""),
                    nick=str(record[15] or ""),
                    country=str(record[5] or ""),
                    team=team,
                    overall=float(record[9] or 0),
                    staff_type=int(record[18] or 0),
                    salary=salary,
                    skills=skills,
                    contract_start=contract_start,
                    contract_end=contract_end,
                    transfer_unlock=transfer_unlock,
                    transfer_locked=transfer_locked,
                )
            )
        return staff

    def get_staff_by_uid(self, uid: str) -> Optional[StaffProfile]:
        for person in self.get_staff(team_only=False):
            if person.uid == uid:
                return person
        return None

    def get_staff_by_name(self, name: str) -> Optional[StaffProfile]:
        needle = name.strip().lower()
        for person in self.get_staff(team_only=False):
            if person.display_name.lower() == needle or person.nick.lower() == needle:
                return person
        return None

    def get_contract_offers(self) -> list[ContractOffer]:
        offers: list[ContractOffer] = []
        for entry in self.slot_data[3]:
            if not isinstance(entry, list) or len(entry) < 16:
                continue
            expires = None
            if entry[1] is not None and hasattr(entry[1], "seconds"):
                expires = datetime.fromtimestamp(entry[1].seconds, tz=timezone.utc)
            salary = int(entry[7] or 0)
            # entry[18]: for FA hires this is often their counter salary ask (not a transfer fee)
            raw_18 = int(entry[18] or 0) if len(entry) > 18 else 0
            round_n = int(entry[17] or 0) if len(entry) > 17 else 0
            counter_salary = raw_18 if round_n > 0 and raw_18 > salary else 0
            fee = 0 if counter_salary else raw_18
            offers.append(
                ContractOffer(
                    person_key=str(entry[3]),
                    team=str(entry[5] or ""),
                    salary=salary,
                    months=int(entry[2] or 0),
                    fee=fee,
                    is_active=bool(entry[11]) if len(entry) > 11 else False,
                    email_uuid=str(entry[15] or ""),
                    negotiation_round=round_n,
                    expires=expires,
                    counter_salary=counter_salary,
                    we_initiated=True,
                )
            )
        return offers

    def estimate_transfer_accept_chance(
        self,
        player: PlayerProfile,
        offer_fee: int | None = None,
        offer_salary: int | None = None,
    ) -> int:
        """Эвристика шанса принятия трансфера (0-95%)."""
        # Hard zero only when calendar-locked and no live offer
        if self.calendar_transfer_lock(player) and not self.has_active_buy_offer(player.nick):
            return 0

        chance = 35.0
        fee = offer_fee if offer_fee is not None else player.market_value
        salary = offer_salary if offer_salary is not None else player.salary

        if player.market_value > 0:
            ratio = fee / max(player.market_value, 1)
            if ratio >= 1.2:
                chance += 25
            elif ratio >= 1.0:
                chance += 15
            elif ratio >= 0.8:
                chance += 5
            else:
                chance -= 15
        else:
            fair = self.suggest_buy_fee(player)
            if fair and fee >= fair:
                chance += 10

        if player.salary > 0 and salary >= player.salary * 1.1:
            chance += 12
        elif player.salary > 0 and salary < player.salary * 0.9:
            chance -= 10

        if player.morale < 35:
            chance += 18
        elif player.morale < 50:
            chance += 8
        elif player.morale > 75:
            chance -= 10

        # Status impact (MentalStatusType + PhysicalStatusType)
        if player.physical_status in (0, 1):  # injured / sick
            chance -= 8
        elif player.status <= 3:  # crushed..depressed
            chance += 12
        elif player.status == 4:  # nervous
            chance += 6
        elif player.status >= 7:  # happy+
            chance -= 8

        if player.team in (None, "", "Free"):
            chance += 20

        # Teamwork proxy (was mislabeled as language)
        if player.language_skill >= 12:
            chance -= 5

        if self.has_active_buy_offer(player.nick):
            chance = max(chance, 55)

        return int(max(5, min(95, round(chance))))

    def days_since_last_map(self) -> Optional[int]:
        results = self.iter_map_results()
        if not results or not self.current_date:
            return None
        last = results[-1].date
        if not last:
            return None
        return max(0, (self.current_date.date() - last.date()).days)

    def upcoming_hints(self) -> list[str]:
        """Простые подсказки по ближайшим событиям из почты/мета."""
        hints: list[str] = []
        cur = self.current_date
        if cur:
            hints.append(f"Игровая дата: {cur.strftime('%d.%m.%Y')}")
        days = self.days_since_last_map()
        if days is not None:
            if days == 0:
                hints.append("Сегодня был матч.")
            else:
                hints.append(f"Дней с последнего матча: {days}")
        unread = [e for e in self.get_emails() if not e.is_read]
        if unread:
            hints.append(f"Непрочитанных писем: {len(unread)}")
            for email in unread[:3]:
                clean = re.sub(r"<[^>]+>", "", str(email.subject)).strip()
                if clean:
                    hints.append(f"✉ {clean[:90]}")
        pending_chats = self.get_pending_dialogues()
        if pending_chats:
            hints.append(f"Разговоров ждут ответа: {len(pending_chats)}")
            for chat in pending_chats[:3]:
                hints.append(f"💬 {chat.person_name}: {chat.text[:80]}")
        active_contracts = [c for c in self.get_contract_offers() if c.is_active]
        if active_contracts:
            names = ", ".join(c.person_key[:24] for c in active_contracts[:3])
            hints.append(f"Активных переговоров по контракту: {len(active_contracts)} ({names})")
        if cur:
            contract_rows: list[tuple[int, PlayerProfile]] = []
            for player in self.get_roster():
                if not player.contract_end:
                    continue
                days_left = (player.contract_end.date() - cur.date()).days
                contract_rows.append((days_left, player))
            contract_rows.sort(key=lambda row: row[0])
            expiring = [row for row in contract_rows if row[0] <= 90]
            if expiring:
                names = ", ".join(f"{p.nick} ({days} дн.)" for days, p in expiring[:2])
                hints.append(f"Контракты истекают за 90 дн.: {len(expiring)} — {names}")
            elif contract_rows:
                days, player = contract_rows[0]
                hints.append(f"Ближайший контракт: {player.nick} через {days} дн.")
        snap = self.get_budget_snapshot()
        if snap.monthly_salaries and snap.cash < snap.monthly_salaries * 3:
            hints.append(
                f"Баланс ниже 3× ФОТ: {snap.cash:,} < {snap.monthly_salaries * 3:,}"
            )
        return hints

    def mail_fingerprint(self) -> str:
        """Стабильный отпечаток actionable-почты + разговоров для автообновления."""
        keys: list[str] = []
        for email in self.get_emails():
            subj = re.sub(r"<[^>]+>", "", str(email.subject)).lower()
            useful = (
                "отчёт скаута" in subj
                or "отчет скаута" in subj
                or "переговоры по трансферу" in subj
                or "переговоры по контракту" in subj
                or "обновление рынка" in subj
                or "выставлен на трансфер" in subj
                or "срочно:" in subj
                or "турнир" in subj
                or "квалификац" in subj
                or "приглашен" in subj
                or "регистрац" in subj
                or "бюджет" in subj
            )
            if useful:
                stamp = email.date.isoformat() if email.date else ""
                keys.append(f"{stamp}|{subj[:100]}|{email.attach_type}|{int(email.is_read)}")

        for chat in self.get_pending_dialogues():
            stamp = chat.date.isoformat() if chat.date else ""
            keys.append(
                f"chat|{stamp}|{chat.person_key}|{chat.scenario_id}|{chat.topic}|{chat.text[:60]}"
            )

        return f"{len(keys)}#" + "||".join(keys[-16:])


def role_name(role_id: int) -> str:
    """Primary role id (1/2) or legacy simplified id (0–5). Prefer player.role_label."""
    if role_id in ROLE_NAMES:
        return ROLE_NAMES[role_id]
    return LEGACY_ROLE_NAMES.get(role_id, f"Роль #{role_id}")


def secondary_role_name(role_id: int) -> str:
    return SECONDARY_ROLE_NAMES.get(role_id, "")


def player_role_label(player: PlayerProfile) -> str:
    return player.role_label


def status_name(status_id: int) -> str:
    return MENTAL_STATUS_NAMES.get(status_id, f"Ментал #{status_id}")


def physical_status_name(status_id: int) -> str:
    return PHYSICAL_STATUS_NAMES.get(status_id, f"Физика #{status_id}")
