from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from .bank import given_name, short_name
from .store import plain

DAY = timedelta(days=1)
SAME_NOTICE = timedelta(minutes=3)
CASH, SAVED = "Efectivo", "Ahorro"
SHAREABLE = ("Comida fuera", "Ocio", "Transporte", "Supermercado", "Café y snacks", "Suscripciones", "Casa")
NAMELESS_SPEND = "Gasto"
UNNAMED = (NAMELESS_SPEND, "Compra con tarjeta", "Débito", "Débito automático", "Pago", "Transferencia", "Depósito")
UNSORTED = ("Otros", "Transferencias")
MANY_PAYEES = re.compile(r"^deuna$|banco|cooperativa", re.I)
LAST_DAY = 31
ONE_OFF = 8
TOLD, TOLD_CASH, TOLD_BANK = "told", "told_cash", "told_bank"
TOLD_LATE, TOLD_EARLY = timedelta(hours=6), timedelta(hours=1)
ROUNDED = 0.5
OUTSIZED, TIMES_THE_BIGGEST = 1000, 5
PURCHASES = ("purchase", "credit")
NO_AMOUNT, NO_NAME, TOO_BIG = "amount", "name", "size"
PAID_EARLY = 5 * DAY


@dataclass
class Move:
    id: str
    at: datetime
    kind: str
    amount: float
    label: str
    category: str = "Otros"
    person: bool = False
    salary: bool = False
    via: str = ""
    balance: float | None = None
    ref: str = ""
    exact: bool = False
    split: "Split | None" = None
    settles: "Split | None" = None
    canceled: bool = False
    name: str = ""
    given: str = ""
    through: str | None = None
    ruled: bool = False
    other: float | None = None
    doubt: str = ""
    repeats: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return self.id if self.label in UNNAMED or MANY_PAYEES.search(self.label) else self.label

    @property
    def told(self) -> bool:
        return self.via in (TOLD, TOLD_CASH, TOLD_BANK)

    @property
    def pocket(self) -> bool:
        return self.via in (TOLD, TOLD_CASH)

    @property
    def effect(self) -> float:
        if self.kind == "card":
            return -self.amount
        if self.via == "credit" or self.pocket:
            return 0.0
        if self.kind in ("in", "refund") or (self.kind, self.via) == ("own", "in"):
            return self.amount
        return -self.amount if self.kind in ("spend", "cash", "saving") or (self.kind, self.via) == ("own", "out") else 0.0


@dataclass
class Passing:
    sender: Move
    receiver: Move | None
    deposits: list[Move]


@dataclass
class Split:
    buy: Move
    people: int
    paid: list[Move] = field(default_factory=list)
    closed: bool = False

    @property
    def share(self) -> float:
        return round(self.buy.amount / self.people, 2)

    @property
    def missing(self) -> int:
        return 0 if self.closed else self.people - 1 - len(self.paid)


@dataclass
class Fixed:
    label: str
    category: str
    amount: float
    day: int
    next: datetime
    times: int
    kind: str


@dataclass
class Payday:
    name: str
    label: str
    amount: float
    days: list[int]
    last: datetime | None
    next: datetime
    stated: bool = False


@dataclass
class Outlook:
    until: datetime
    days: int
    parts: dict[str, float]
    bills: list[Fixed]
    free: float | None
    leftover: float | None
    everyday: float


@dataclass
class Month:
    start: datetime
    end: datetime
    before: datetime
    cut: datetime
    spent: float
    same_days: float | None
    received: float


@dataclass
class Span:
    start: datetime
    end: datetime
    amount: float
    untold: float
    open: bool = False


def _month_end(at: datetime) -> int:
    return ((at.replace(day=28) + 4 * DAY).replace(day=1) - DAY).day


def _on_day(at: datetime, day: int) -> bool:
    return at.day == min(day, _month_end(at))


def _next_month(at: datetime) -> datetime:
    following = (at.replace(day=28) + 4 * DAY).replace(day=1)
    return following.replace(day=min(at.day, _month_end(following)))


def midnight(at: datetime) -> datetime:
    return at.replace(hour=0, minute=0, second=0, microsecond=0)


def week_start(at: datetime) -> datetime:
    return midnight(at) - timedelta(days=at.weekday())


def month_start(at: datetime, back: int = 0) -> datetime:
    start = midnight(at).replace(day=1)
    for _ in range(back):
        start = (start - DAY).replace(day=1)
    return start


def around(moves: list[Move], start: datetime, end: datetime) -> list[Move]:
    first, last = (bisect_left(moves, at, key=lambda m: m.at) for at in (start - SAME_NOTICE, end + SAME_NOTICE))
    return moves[first:last]


class Picture:
    def __init__(self, moves: list[Move], now: datetime, tz: ZoneInfo, fixes: dict | None = None,
                 stated: tuple[datetime, float] | None = None, cash: tuple[datetime, float] | None = None):
        fixes = fixes or {}
        self.now, self.tz = now.astimezone(tz), tz
        self.ignored, self.categories = set(fixes.get("ignored") or []), fixes.get("categories") or {}
        self.learned, self.names = fixes.get("learned") or {}, fixes.get("names") or {}
        self.not_mine = set(fixes.get("not_mine") or [])
        self.rules = [dict(rule) for rule in fixes.get("rules") or []]
        self.gone = {each for group in (fixes.get("dismissed") or {}).values() for each in group}
        self.confirmed, self.amounts = set(fixes.get("confirmed") or []), fixes.get("amounts") or {}
        self.unsure, self.hides_forecast = fixes.get("unsure") or {}, bool(fixes.get("hide_forecast"))
        self.stated_payday = fixes.get("payday") or {}
        self.dismissed: list[Move] = []
        self.held: list[Move] = []
        self.passing: list[Passing] = []
        self.on_its_way: list[Move] = []
        self.moves = self._without_doubts(self._clean(moves))
        self.has_credit = any(m.kind == "spend" and m.via == "credit" for m in self.moves)
        self.payday = self._payday()
        self.fixed = self._fixed()
        self.splits = self._splits()
        self.spans, self.cash_per_day, self.wallet = self._cash(cash)
        self.fixed_labels = {f.label for f in self.fixed}
        self.everyday = self._everyday()
        self.balance = self._balance(stated)
        self._forecast()

    def _clean(self, moves: list[Move]) -> list[Move]:
        kept: list[Move] = []
        told: list[Move] = []
        moves = sorted((m for m in moves if m.at <= self.now + timedelta(minutes=1)), key=lambda m: m.at)
        self._one_label_each(moves)
        for m in moves:
            m.at = m.at.astimezone(self.tz)
            m.amount = self.amounts.get(m.id, m.amount)
            m.other = None if m.id in self.confirmed else self.unsure.get(m.id)
            m.doubt, m.ruled = "", False
            m.given = self.names.get(m.label) or (given_name(m.label) if m.person else m.label)
            m.name = self.names.get(m.label) or (short_name(m.label) if m.person else m.label)
            m.through = None
            m.category = self.categories.get(m.id) or self.categories.get(m.label) or (
                m.category if m.category != "Otros" or m.person else self.learned.get(m.label, m.category))
            m.split = m.settles = None
            m.canceled = False
            if m.told and m.id in self.gone:
                self.dismissed.append(m)
                continue
            if m.told:
                m.repeats = []
                told.append(m)
                continue
            twin = next((k for k in reversed(kept[-12:]) if self._same_notice(k, m)), None)
            if twin is None:
                m.repeats = []
                kept.append(m)
            elif twin.label in UNNAMED and m.label not in UNNAMED:
                m.repeats = [twin.id, *twin.repeats]
                kept[kept.index(twin)] = m
            else:
                twin.repeats.append(m.id)
        self.dismissed += [m for m in kept if {m.id, *m.repeats} & self.gone]
        kept = [m for m in kept if not {m.id, *m.repeats} & self.gone]
        for m in kept:
            if m.kind == "refund":
                paid = next((k for k in reversed(around(kept, m.at - 60 * DAY, m.at))
                             if k.kind == "spend" and not k.canceled and k.at < m.at
                             and k.amount == m.amount and m.at - k.at < 60 * DAY
                             and (k.label == m.label or m.label == "Reverso")), None)
                if paid:
                    paid.canceled = m.canceled = True
                    m.via = "credit" if paid.via == "credit" else m.via
        mine = self._follow_rules(kept)
        self._set_aside(kept, mine)
        for m in kept:
            if m.kind == "in" and not m.salary and not m.canceled:
                near = timedelta(minutes=15)
                sent = next((k for k in around(kept, m.at - near, m.at + near) if k.kind == "spend" and k.via == "transfer"
                             and k.amount == m.amount and abs(k.at - m.at) < near and not k.canceled), None)
                if sent:
                    sent.canceled = m.canceled = True
        self._follow_concepts(kept)
        return self._with_told(kept, told)

    def _follow_rules(self, moves: list[Move]) -> set[str]:
        mine = set()
        for m in moves:
            for rule in self.rules:
                if rule["label"] != m.label or rule["kind"] != m.kind or m.canceled \
                        or not rule["min"] - 0.005 < m.amount < rule["max"] + 0.005:
                    continue
                if "category" in rule:
                    m.ruled = True
                    m.category = self.categories.get(m.id) or rule["category"]
                elif rule["mine"]:
                    mine.add(m.id)
                else:
                    m.canceled, m.through = True, ""
        return mine

    def _without_doubts(self, moves: list[Move]) -> list[Move]:
        known, biggest = {notice.id for notice in self.noticed_too.values()}, 0.0
        counted = []
        for m in moves:
            m.doubt = "" if m.canceled or m.told or {m.id, *m.repeats} & self.confirmed else self._doubt(m, biggest, m.id in known)
            if m.doubt:
                self.held.append(m)
                continue
            counted.append(m)
            if m.kind == "spend":
                biggest = max(biggest, m.amount)
        return counted

    def _doubt(self, m: Move, biggest: float, known: bool) -> str:
        if known:
            return ""
        if m.other:
            return NO_AMOUNT
        if m.kind != "spend" or m.via not in (*PURCHASES, "payment", "debit"):
            return ""
        if m.amount > max(OUTSIZED, TIMES_THE_BIGGEST * biggest):
            return TOO_BIG
        return NO_NAME if m.via in PURCHASES and m.label in UNNAMED and m.id not in self.categories else ""

    def _with_told(self, kept: list[Move], told: list[Move]) -> list[Move]:
        self.noticed_too: dict[str, Move] = {}
        claimed: set[str] = set()
        for m in told:
            same = [k for k in around(kept, midnight(m.at) - TOLD_LATE, m.at + TOLD_EARLY)
                    if k.id not in claimed and self._same_spend(m, k)]
            if not same:
                continue
            notice = min(same, key=lambda k: (abs(k.amount - m.amount), abs(k.at - m.at)))
            claimed.add(notice.id)
            self.noticed_too[m.id] = notice
            if notice.category in UNSORTED and not notice.ruled and not {notice.id, notice.label} & {*self.categories}:
                notice.category = m.category
            if notice.label in UNNAMED and notice.via != "transfer":
                notice.label, notice.name, notice.given = m.label, m.name, m.given
        return sorted([*kept, *(m for m in told if m.id not in self.noticed_too)], key=lambda m: m.at)

    @staticmethod
    def _same_spend(told: Move, notice: Move) -> bool:
        if told.via == TOLD_CASH or notice.kind != "spend" or notice.canceled:
            return False
        if notice.at > told.at + TOLD_EARLY or (notice.at < told.at - TOLD_LATE and notice.at.date() != told.at.date()):
            return False
        words = {w for w in plain(told.label).split() if len(w) > 2} if told.label not in UNNAMED else set()
        named = bool(words & {*plain(f"{notice.name} {notice.label}").split()})
        if abs(told.amount - notice.amount) > (ROUNDED if named else 0.005):
            return False
        return named or told.via == TOLD_BANK or told.label in UNNAMED or notice.category in (*UNSORTED, told.category)

    def _one_label_each(self, moves: list[Move]) -> None:
        first: dict[str, str] = {}

        def same(label: str) -> str:
            return " ".join(sorted(plain(label).split()))
        for m in moves:
            if m.person:
                m.label = first.setdefault(same(m.label), m.label)
        self.categories = {first.get(same(label), label): category for label, category in self.categories.items()}
        self.names = {first.get(same(label), label): name for label, name in self.names.items()}
        for rule in self.rules:
            rule["label"] = first.get(same(rule["label"]), rule["label"])

    def _set_aside(self, moves: list[Move], mine: set[str]) -> None:
        deposits = defaultdict(list)
        for m in moves:
            if m.kind == "in" and not m.salary and not m.canceled and m.id not in mine:
                deposits[m.label].append(m)
        for label, pays in deposits.items():
            if f"not_mine:{label}" in self.ignored:
                continue
            claimed: list[Move] = []
            runs = []
            for pay in pays:
                run = self._passed_on(pay, [m for m in around(moves, pay.at, pay.at + 3 * DAY) if m not in claimed])
                claimed += run
                runs.append(run)
            receivers = Counter(run[0].label for run in runs if run)
            receiver, times = receivers.most_common(1)[0] if receivers else ("", 0)
            if label not in self.not_mine and (times < 2 or times <= len(pays) / 2):
                continue
            sent = [m for run in runs if run and run[0].label == receiver for m in run]
            self.on_its_way += [pay for pay, run in zip(pays, runs) if not run or run[0].label != receiver]
            for m in pays:
                m.canceled, m.through = True, sent[0].name if sent else ""
            for m in sent:
                m.canceled, m.through = True, pays[0].name
            self.passing.append(Passing(pays[-1], sent[-1] if sent else None, pays))

    @staticmethod
    def _passed_on(pay: Move, moves: list[Move]) -> list[Move]:
        sent = defaultdict(list)
        for m in moves:
            if m.kind == "spend" and m.via == "transfer" and m.person and not m.canceled and m.label != pay.label \
                    and timedelta(0) <= m.at - pay.at < 3 * DAY:
                sent[m.label].append(m)
        for outs in sent.values():
            for start in range(len(outs)):
                for end in range(start + 1, len(outs) + 1):
                    if abs(sum(m.amount for m in outs[start:end]) - pay.amount) < 0.005:
                        return outs[start:end]
        return []

    def _follow_concepts(self, moves: list[Move]) -> None:
        told = defaultdict(Counter)
        sent = [m for m in moves if m.person and m.kind == "spend" and not m.ruled and m.label not in self.categories]
        for m in sent:
            if m.category not in UNSORTED:
                told[m.label][m.category] += 1
        for m in sent:
            if m.category in UNSORTED and len(told[m.label]) == 1 and sum(told[m.label].values()) > 1:
                m.category = next(iter(told[m.label]))

    def unsorted(self, since: datetime) -> list[list[Move]]:
        groups = defaultdict(list)
        for m in self.spends(since, self.now + DAY):
            if m.category in UNSORTED and not m.ruled and not MANY_PAYEES.search(m.label) \
                    and m.label not in (*UNNAMED, *self.categories):
                groups[m.label].append(m)
        return sorted(groups.values(), key=lambda g: -sum(self.cost(m) for m in g))

    def unclear(self, m: Move) -> bool:
        return m.kind == "spend" and self.is_spend(m) and m.category in UNSORTED and not m.ruled \
            and not {m.id, m.label} & {*self.categories}

    @staticmethod
    def _same_notice(a: Move, b: Move) -> bool:
        if a.kind != b.kind or a.amount != b.amount or abs(b.at - a.at) > SAME_NOTICE:
            return False
        if (a.ref and b.ref and a.ref != b.ref) or (a.kind == "own" and a.via != b.via):
            return False
        if a.label != b.label:
            return a.label in UNNAMED or b.label in UNNAMED
        return bool(a.ref and a.ref == b.ref) or (a.exact and b.exact and a.at == b.at)

    def is_spend(self, m: Move) -> bool:
        if m.canceled or m.category == SAVED:
            return False
        return m.kind == "spend" or (m.kind == "card" and not self.has_credit)

    @staticmethod
    def cost(m: Move) -> float:
        return m.split.share if m.split else m.amount

    def _payday(self) -> Payday | None:
        seen, stated = self._seen_payday(), self.stated_payday
        if not stated:
            return seen
        last = seen.last if seen else None
        date = datetime.fromisoformat(stated["date"]).replace(tzinfo=self.tz) if stated.get("date") else None
        coming = date and date > midnight(self.now) and not (last and last >= date - PAID_EARLY)
        name, label, amount = (seen.name, seen.label, seen.amount) if seen else ("sueldo", "Sueldo", 0.0)
        return Payday(name, label, amount, stated["days"], last, date if coming else self._next_payday(stated["days"], last), True)

    def _next_payday(self, days: list[int], last: datetime | None) -> datetime:
        next_at = midnight(self.now) + DAY
        while not any(_on_day(next_at, d) for d in days) or last and (next_at - last) / DAY < 7:
            next_at += DAY
        return next_at

    def _seen_payday(self) -> Payday | None:
        payers = defaultdict(list)
        for m in self.moves:
            if m.kind == "in" and not m.canceled:
                payers["Sueldo" if m.salary else m.label].append(m)
        best = None
        for label, pays in payers.items():
            if f"payday:{label}" in self.ignored:
                continue
            gaps = [(b.at - a.at) / DAY for a, b in zip(pays, pays[1:])]
            steady = [g for g in gaps if 11 <= g <= 19 or 26 <= g <= 35]
            alike = max(p.amount for p in pays) <= 1.6 * min(p.amount for p in pays)
            if pays[0].salary:
                fits = True
            else:
                fits = len(pays) >= 2 and alike and len(steady) == len(gaps) and pays[-1].amount >= 40
            if fits and self.now - pays[-1].at < 45 * DAY and (best is None or sum(p.amount for p in pays[-2:]) >
                                                               sum(p.amount for p in best[1][-2:])):
                best = (label, pays)
        if not best:
            return None
        label, pays = best
        groups: list[list[int]] = []
        for day in sorted(LAST_DAY if p.at.day >= 28 else p.at.day for p in pays[-8:]):
            if groups and day - groups[-1][-1] <= 3:
                groups[-1].append(day)
            else:
                groups.append([day])
        if len(groups) > 1 and groups[0][0] <= 2 and groups[-1][-1] == LAST_DAY:
            groups.pop(0)
        days = [Counter(g).most_common(1)[0][0] for g in groups]
        return Payday("sueldo" if pays[0].salary else "depósito", label, pays[-1].amount, days, pays[-1].at,
                      self._next_payday(days, pays[-1].at))

    def _fixed(self) -> list[Fixed]:
        groups = defaultdict(list)
        for m in self.moves:
            if m.kind in ("saving", "own") or (m.kind == "spend" and not m.canceled and m.label not in UNNAMED):
                groups[m.label].append(m)
        found = []
        for label, charges in groups.items():
            if f"fixed:{label}" in self.ignored:
                continue
            apart = [m for i, m in enumerate(charges) if not i or m.at - charges[i - 1].at > DAY]
            gaps = [(b.at - a.at) / DAY for a, b in zip(apart, apart[1:])]
            monthly = [g for g in gaps if abs(g - 30.4) <= 3]
            if not gaps or len(monthly) / len(gaps) < 0.6:
                continue
            last = charges[-1]
            alike = max(m.amount for m in charges) <= 1.35 * min(m.amount for m in charges)
            if not alike or (len(apart) < 3 and last.via != "service" and last.category not in (
                    "Suscripciones", "Celular e internet", "Casa") and len({m.amount for m in charges}) > 1):
                continue
            coming = _next_month(last.at).replace(hour=9, minute=0)
            if coming < self.now - 10 * DAY:
                continue
            found.append(Fixed(label, last.category, last.amount, last.at.day, coming, len(apart), last.kind))
        return sorted(found, key=lambda f: f.day)

    def _splits(self) -> list[Split]:
        splits: dict[str, Split] = {}
        for pay in self.moves:
            if pay.kind != "in" or not pay.person or pay.canceled or (self.payday and pay.label == self.payday.label):
                continue
            best = None
            for buy in reversed(around(self.moves, pay.at - 4 * DAY, pay.at)):
                if not (self.is_spend(buy) and not buy.person and buy.category in SHAREABLE and buy.at < pay.at
                        and pay.at - buy.at < 4 * DAY) or f"split:{buy.id}" in self.ignored:
                    continue
                known = splits.get(buy.id)
                for people in range(2, 6):
                    if known and (known.people != people or not known.missing
                                  or any(p.label == pay.label for p in known.paid)):
                        continue
                    miss = abs(buy.amount / people - pay.amount)
                    if miss <= 0.02 and (best is None or miss < best[2] - 0.004):
                        best = (buy, people, miss)
            if best:
                split = splits.setdefault(best[0].id, Split(best[0], best[1]))
                split.paid.append(pay)
                pay.settles = best[0].split = split
        for split in splits.values():
            split.closed = f"paid:{split.buy.id}" in self.ignored
        return list(splits.values())

    def _cash(self, stated: tuple[datetime, float] | None) -> tuple[list[Span], float, float]:
        held = [(m.at, m.amount, 0.0) for m in self.moves if m.kind == "cash" and not m.canceled]
        if stated:
            held = sorted([*held, (stated[0].astimezone(self.tz), stated[1], stated[1])], key=lambda each: each[0])
        if not held:
            return [], 0.0, 0.0
        spans = []
        for a, b in zip(held, held[1:]):
            amount = max(0.0, a[1] - b[2])
            spans.append(Span(a[0], b[0], amount, max(0.0, amount - self.pocket_spent(a[0], b[0], self.moves))))
        recent, (at, amount, _) = spans[-6:], held[-1]
        left = max(0.0, amount - self.pocket_spent(at, self.now + DAY, self.moves))
        days = sum((s.end - s.start) / DAY for s in recent)
        per_day = sum(s.amount for s in recent) / days if days >= 3 else amount / 14
        untold = sum(s.untold for s in recent) / days if days >= 3 else left / 14
        spans.append(Span(at, at + DAY * (left / untold if untold else 14), amount, left if untold else 0.0, True))
        return spans, round(per_day, 2), round(max(0.0, left - untold * ((self.now - at) / DAY)), 2)

    @staticmethod
    def pocket_spent(start: datetime, end: datetime, moves: list[Move]) -> float:
        return sum(m.amount for m in moves if m.pocket and not m.canceled and start <= m.at < end)

    def cash_spent(self, start: datetime, end: datetime) -> float:
        end = min(end, self.now)
        total = 0.0
        for s in self.spans:
            shared = min(end, s.end) - max(start, s.start)
            if shared > timedelta(0):
                total += s.untold * (shared / max(s.end - s.start, timedelta(minutes=1)))
        return total

    def spends(self, start: datetime, end: datetime) -> list[Move]:
        return [m for m in around(self.moves, start, end) if self.is_spend(m) and start <= m.at < end]

    def bank_spent(self, start: datetime, end: datetime) -> float:
        return sum(self.cost(m) for m in self.spends(start, end))

    def spent(self, start: datetime, end: datetime) -> float:
        return round(self.bank_spent(start, end) + self.cash_spent(start, end), 2)

    def by_category(self, start: datetime, end: datetime) -> list[tuple[str, float]]:
        totals = Counter({CASH: self.cash_spent(start, end)})
        for m in self.spends(start, end):
            totals[m.category] += self.cost(m)
        return [(c, round(v, 2)) for c, v in totals.most_common() if v >= 0.01]

    def _everyday(self) -> float:
        self.one_offs: list[Move] = []
        self.usual, self.usual_days = [], 7.0
        if not self.moves:
            return 0.0
        start = max(self.moves[0].at, self.now - 28 * DAY)
        days = max(7.0, (self.now - start) / DAY)
        loose = [m for m in self.spends(start, self.now + DAY) if m.label not in self.fixed_labels]
        usual, visits = median(self.cost(m) for m in loose) if loose else 0, Counter(m.label for m in loose)
        self.one_offs = [m for m in loose if visits[m.label] == 1 and self.cost(m) > ONE_OFF * usual]
        self.usual, self.usual_days = [m for m in loose if m not in self.one_offs], days
        return round((sum(self.cost(m) for m in self.usual) + self.cash_spent(start, self.now)) / days, 2)

    def _flow(self, since: datetime) -> float:
        return sum(m.effect for m in self.moves if m.at > since and not m.canceled)

    def _balance(self, stated: tuple[datetime, float] | None) -> float | None:
        noted = [(m.at, m.balance) for m in self.moves if m.balance is not None and m.via != "credit"]
        self.balance_from = None
        if stated:
            noted.append((stated[0].astimezone(self.tz), stated[1]))
        if not noted:
            return None
        at, balance = max(noted, key=lambda n: n[0])
        self.balance_from = at
        self.not_his = sum(m.amount for m in self.on_its_way if m.at >= at)
        return round(balance + sum(m.effect for m in self.moves if m.at > at), 2)

    def suspect(self) -> Move | None:
        out = [m for m in self.moves if m.effect < 0 and self.balance_from and m.at > self.balance_from]
        return max(out, key=lambda m: -m.effect, default=None)

    def outlook(self, until: datetime) -> Outlook:
        pay, days = self.payday, max(1, round((until - midnight(self.now)) / DAY))
        bills, parts = [], {}
        for each in self.fixed:
            at = each.next
            while at < until:
                if at > self.now:
                    bills.append(replace(each, next=at))
                at = _next_month(at)
        if self.moves and self.now - self.moves[0].at >= 14 * DAY:
            if self.balance is not None:
                parts = {"balance": self.balance, "not_his": -self.not_his, "wallet": self.wallet}
            elif pay and pay.last:
                parts = {"salary": pay.amount, "flow": self._flow(pay.last), "wallet": self.wallet}
        if not parts:
            return Outlook(until, days, {}, bills, None, None, self.everyday)
        if pay and pay.amount:
            parts["income"] = pay.amount * self._paydays_before(until)
        parts = {name: round(amount, 2) for name, amount in parts.items()}
        free = round(sum(parts.values()) - sum(b.amount for b in bills), 2)
        return Outlook(until, days, parts, bills, free, round(free - round(self.everyday * days, 2), 2), self.everyday)

    def _paydays_before(self, until: datetime) -> int:
        at, times = self.payday.next, 0
        while at < until:
            times += at == self.payday.next or any(_on_day(at, d) for d in self.payday.days)
            at += DAY
        return times

    def _forecast(self) -> None:
        month_end = month_start(self.now + 3 * DAY).replace(day=28) + 4 * DAY
        self.until = self.payday.next if self.payday else month_start(month_end)
        self.ahead = self.outlook(self.until)
        self.days, self.bills, self.free, self.leftover = (self.ahead.days, self.ahead.bills, self.ahead.free,
                                                           self.ahead.leftover)
        self.runs_out = None if self.free is None else \
            self.now + DAY * min(400.0, max(0.0, self.free / max(1.0, self.everyday)))

    def month(self) -> Month:
        back = 1 if self.now.day < 4 else 0
        start, before = month_start(self.now, back), month_start(self.now, back + 1)
        end = month_start(self.now) if back else midnight(self.now) + DAY
        cut = start if back else min(start, before + self.now.day * DAY)
        known = bool(self.moves) and self.moves[0].at <= before + 3 * DAY
        return Month(start, end, before, cut, self.spent(start, end), self.spent(before, cut) if known else None,
                     round(sum(m.amount for m in self.moves if m.kind == "in" and not m.canceled and not m.settles
                               and start <= m.at < end), 2))

    def running(self, start: datetime, end: datetime) -> list[float]:
        days = max(0, (min(end, self.now + DAY) - start).days)
        return [self.spent(start, start + (day + 1) * DAY) for day in range(days)]

    def weekdays(self) -> list[float]:
        monday = week_start(self.now) - 28 * DAY
        if not self.moves or self.moves[0].at > monday:
            return []
        spent = [[self.spent(at, at + DAY) for at in (monday + (7 * week + day) * DAY for week in range(4))] for day in range(7)]
        return [median(day) for day in spent] + [sum(map(sum, spent)) / 28]

    def usual_week(self) -> tuple[float, dict[str, float]] | None:
        start, elapsed = week_start(self.now), self.now - week_start(self.now)
        past = [start - timedelta(weeks=n) for n in range(1, 5)]
        past = [p for p in past if self.moves and p >= week_start(self.moves[0].at)]
        if len(past) < 2:
            return None
        by_category: Counter = Counter()
        for p in past:
            for category, amount in self.by_category(p, p + elapsed):
                by_category[category] += amount / len(past)
        return sum(self.spent(p, p + elapsed) for p in past) / len(past), dict(by_category)

    def charged_twice(self, m: Move) -> Move | None:
        if m.kind != "spend" or m.person or m.canceled:
            return None
        alike = [k for k in self.moves if k.kind == "spend" and k.label == m.label and k.amount == m.amount]
        pairs = [(a, b) for a, b in zip(alike, alike[1:]) if b.at - a.at < timedelta(minutes=30)]
        if len(pairs) == 1 and pairs[0][1] is m:
            return pairs[0][0]
        return None

    def raised(self, m: Move) -> float | None:
        past = [k for k in self.moves if k.label == m.label and k.kind == "spend" and k.at < m.at - 20 * DAY]
        if len(past) >= 2 and len({k.amount for k in past}) == 1 and past[0].amount < m.amount <= 2 * past[0].amount \
                and any(abs((m.at - k.at) / DAY - 30.4) <= 4 for k in past[-1:]):
            return past[0].amount
        return None
