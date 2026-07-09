from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class PlayerProfile:
    nick: str
    team: Optional[str] = None
    first_name: str = ""
    last_name: str = ""
    country: str = ""
    overall: float = 0.0  # PR / репутация (поле сейва [9])
    skill: float = 0.0  # форма / общий игровой рейтинг (поле [22])
    role: int = -1  # primary field[18]: 1=AWPer, 2=Rifler
    secondary_role: int = -1  # field[19]: 0 Entry, 1 Support, 2 Lurker, 8 2nd Sniper
    is_igl: bool = False  # field[23]
    salary: int = 0
    morale: int = 50  # derived from MentalStatusType (GetMentalPercent)
    market_value: int = 0
    potential: int = 0
    # Атрибуты 0–19 из PlayerAttributes (Skill/AWP/.../Endurance), не карты
    map_skills: dict[int, float] = field(default_factory=dict)
    language_skill: float = 0.0  # Teamwork attr (index 9)
    status: int = 6  # MentalStatusType (default Calm)
    status_name: str = "Спокоен"
    physical_status: int = 4  # PhysicalStatusType (default Active)
    physical_status_name: str = "Активен"
    is_starter: bool = False
    is_bench: bool = False
    contract_start: Optional[datetime] = None
    contract_end: Optional[datetime] = None
    transfer_unlock: Optional[datetime] = None
    transfer_locked: bool = False
    age: int = 0
    uid: str = ""
    retired: bool = False  # record[43] — нельзя предложить контракт

    @property
    def attrs(self) -> dict[int, float]:
        return self.map_skills

    @property
    def pr(self) -> float:
        return self.overall

    @property
    def role_label(self) -> str:
        """In-game style: IGL · AWPer+Support · Rifler+Lurker · etc."""
        bits: list[str] = []
        if self.is_igl:
            bits.append("IGL")
        primary = {1: "AWPer", 2: "Rifler"}.get(self.role, "")
        secondary = {
            0: "Entry",
            1: "Support",
            2: "Lurker",
            8: "2nd Sniper",
        }.get(self.secondary_role, "")
        if primary and secondary:
            bits.append(f"{primary}+{secondary}")
        elif primary:
            bits.append(primary)
        elif secondary:
            bits.append(secondary)
        return " · ".join(bits) if bits else "—"

    def covers_tech_role(self, tech: str) -> bool:
        """Whether this player can fill a scout technical role."""
        t = tech.lower()
        if t == "igl":
            return self.is_igl
        if t in ("awper", "awp"):
            return self.role == 1
        if t == "rifler":
            return self.role == 2
        if t == "entry":
            return self.secondary_role == 0 or (self.role == 2 and self.secondary_role < 0)
        if t == "support":
            return self.secondary_role == 1
        if t == "lurker":
            return self.secondary_role == 2
        if t in ("2nd sniper", "second sniper", "sniper"):
            return self.secondary_role == 8
        return False


@dataclass
class MapPlayerStats:
    nick: str
    rating: float
    kills: int
    deaths: int
    assists: int
    adr: float
    rounds: int

    @property
    def kd(self) -> float:
        return self.kills / self.deaths if self.deaths else float(self.kills)


@dataclass
class MapResult:
    map_id: str
    date: Optional[datetime]
    map_name: str
    map_index: int
    won: bool
    rounds_won: int
    rounds_lost: int
    opponent: str
    players: list[MapPlayerStats] = field(default_factory=list)


@dataclass
class TransferListing:
    nick: str
    from_team: str
    price: int
    salary: int
    age: int


@dataclass
class TransferOffer:
    player_nick: str
    buyer_team: str
    seller_team: str
    fee: int
    salary: int
    counter_salary: int
    negotiation_round: int
    offer_value: int
    is_active: bool
    email_uuid: str
    expires: Optional[datetime] = None
    player_willing: bool = True
    counter_fee: int = 0


@dataclass
class EmailMessage:
    subject: str
    body: str
    date: Optional[datetime]
    attach_type: int
    player_nicks: list[str] = field(default_factory=list)
    offer_uuids: list[str] = field(default_factory=list)
    is_read: bool = True
    is_outgoing: bool = False  # we sent it (outbox / «От имени OURTEAM»)


@dataclass
class DialogueChoice:
    uid: str
    text: str


@dataclass
class DialogueMessage:
    """In-game social chat / 'Разговор' (SlotData[17])."""
    person_key: str
    person_name: str
    person_kind: int  # 1=player, 2=staff
    topic: int
    topic_name: str
    text: str
    date: Optional[datetime]
    needs_reply: bool
    choices: list[DialogueChoice] = field(default_factory=list)
    scenario_id: int = 0
    answered: bool = False


@dataclass
class StaffProfile:
    uid: str
    first_name: str
    last_name: str
    nick: str
    country: str
    team: Optional[str]
    overall: float
    staff_type: int
    salary: int = 0
    skills: dict[int, float] = field(default_factory=dict)
    contract_start: Optional[datetime] = None
    contract_end: Optional[datetime] = None
    transfer_unlock: Optional[datetime] = None
    transfer_locked: bool = False

    @property
    def display_name(self) -> str:
        full = f"{self.first_name} {self.last_name}".strip()
        return full or self.nick or self.uid[:8]


@dataclass
class ContractOffer:
    person_key: str  # nick or staff uid
    team: str
    salary: int  # our current offer salary
    months: int
    fee: int
    is_active: bool
    email_uuid: str
    negotiation_round: int = 0
    expires: Optional[datetime] = None
    counter_salary: int = 0  # their ask (entry[18] / body «встречная цифра»)
    we_initiated: bool = True  # club sent first offer (typical hire)


@dataclass
class TeamStanding:
    tag: str
    name: str
    country: str
    rating: int
    cash: int
    starters: list[str] = field(default_factory=list)


@dataclass
class BudgetSnapshot:
    """Финансы клуба.

    cash = стартовый капитал команды + сумма ledger (как «Общий баланс» в UI).
    expense_* = накопленные категории расходов из SlotData[25][0..4]
    (не путать с кассой!).
    """

    cash: int
    total_income: int
    total_expense: int
    expense_salaries: int  # slot25[0] — зарплаты (накоплено)
    expense_other: int  # slot25[1]
    expense_marketing: int  # slot25[2]
    expense_operating: int  # slot25[3]
    expense_transfers: int  # slot25[4]
    monthly_salaries: int  # текущий ФОТ игроки+штат
    month_income: int
    month_expense: int
    recent_income: int
    recent_expense: int
    starting_capital: int = 0

    # Совместимость со старыми полями (больше не «операционный бюджет»)
    @property
    def reserved(self) -> int:
        return 0

    @property
    def operating(self) -> int:
        return self.expense_marketing

    @property
    def safe_threshold(self) -> int:
        # Мягкий резерв: ~2 месяца ФОТ
        return max(self.expense_operating, self.monthly_salaries * 2)

    @property
    def projected(self) -> int:
        return self.expense_transfers


@dataclass
class SponsorDeal:
    """Один пакет условий спонсора (требование + награда)."""

    req_type: int
    reward_cash: int
    reward_item: str = ""
    active: bool = False
    raw_req: list = field(default_factory=list)


# In-game sponsor tiers map to prestige 0..4 (D→S).
SPONSOR_TIER_BY_PRESTIGE = {0: "D", 1: "C", 2: "B", 3: "A", 4: "S"}
SPONSOR_TIER_HINT = {
    "D": "стартовый / лёгкий вход",
    "C": "норма для новичка",
    "B": "средний клуб",
    "A": "сильный состав / PR",
    "S": "топ — берите только если шанс ≥40%",
}


@dataclass
class SponsorProfile:
    sid: str
    name: str
    description: str = ""
    brand: str = ""
    country: str = ""
    prestige: int = 0  # field[5], 0..4 → tier D/C/B/A/S
    sponsor_type: int = 0
    type_name: str = ""
    tier_flag: int = 0
    teams: list[str] = field(default_factory=list)
    deals: list[SponsorDeal] = field(default_factory=list)
    is_ours: bool = False
    available_from: Optional[datetime] = None  # item[8] — red lock until this date

    @property
    def tier(self) -> str:
        """UI tier letter: D < C < B < A < S (from prestige)."""
        return SPONSOR_TIER_BY_PRESTIGE.get(int(self.prestige), "?")

    @property
    def tier_hint(self) -> str:
        return SPONSOR_TIER_HINT.get(self.tier, "")

    def is_available(self, now: Optional[datetime] = None) -> bool:
        if self.available_from is None:
            return True
        if now is None:
            return True
        return self.available_from <= now

    @property
    def active_cash(self) -> int:
        return sum(d.reward_cash for d in self.deals if d.active and d.reward_cash > 0)

    @property
    def max_cash(self) -> int:
        vals = [d.reward_cash for d in self.deals if d.reward_cash > 0]
        return max(vals) if vals else 0

    @property
    def potential_cash(self) -> int:
        return sum(d.reward_cash for d in self.deals if d.reward_cash > 0)


@dataclass
class Recommendation:
    priority: str  # high / medium / low
    category: str
    title: str
    detail: str
    meta: dict = field(default_factory=dict)
