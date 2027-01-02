from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import sqlite3
from calendar import monthrange
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from . import bridge, settings
from .group import GroupError, notify, page_url
from .store import MONTHS, aliases, connect, groups_of, iso, jid, load, name_of, note_sent, parse, plain
from .wording import listed, usd

log = logging.getLogger("anton")

ACTIONS = ("configure", "status", "pay", "confirm", "reject", "spend", "adjust", "undo", "history", "page")
REQUIRED = {"treasurer": "quién es el tesorero", "monthly_fee": "de cuánto es la cuota", "due_day": "qué día vence",
            "members": "quiénes ponen la cuota", "public_debts": "si lo que debe cada uno se ve en el grupo o va por privado"}
MONTH = re.compile(r"\d{4}-(?:0[1-9]|1[0-2])")
MOST_CENTS = 10 ** 9
MONTHS_AWAY = 24
MONTHS_SHOWN = 12
EXPENSES_SHOWN = 30
REMIND_HOURS = range(9, 21)
KEY_TTL = timedelta(days=30)
COOKIE = "anton_fund"


class Denied(Exception):
    pass


@contextmanager
def _changing():
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _save(conn: sqlite3.Connection, chat: str, data: dict) -> None:
    conn.execute("INSERT INTO funds(chat, data) VALUES (?, ?) ON CONFLICT(chat) DO UPDATE SET data = excluded.data",
                 (chat, json.dumps(data, ensure_ascii=False)))


def _stored(conn: sqlite3.Connection, chat: str) -> dict | None:
    row = conn.execute("SELECT data FROM funds WHERE chat = ?", (chat,)).fetchone()
    return json.loads(row["data"]) if row else None


def _current(conn: sqlite3.Connection, chat: str, now: datetime) -> dict:
    data = _stored(conn, chat)
    if data is None or not data["enabled"]:
        raise GroupError("este grupo no tiene un fondo prendido. Lo prende mi capitán con action configure.")
    _post_charges(conn, chat, data, now)
    return data


def _month(now: datetime) -> str:
    return f"{now.astimezone(settings.tz()):%Y-%m}"


def _after(month: str, steps: int = 1) -> str:
    year, number = map(int, month.split("-"))
    year, number = divmod(year * 12 + number - 1 + steps, 12)
    return f"{year:04d}-{number + 1:02d}"


def _distance(start: str, end: str) -> int:
    (a, b), (c, d) = (map(int, month.split("-")) for month in (start, end))
    return (c - a) * 12 + d - b


def _span(start: str, end: str) -> list[str]:
    return [_after(start, step) for step in range(_distance(start, end) + 1)]


def month_label(month: str, now: datetime) -> str:
    year, number = month.split("-")
    return MONTHS[int(number) - 1] + ("" if year == _month(now)[:4] else f" de {year}")


def _asked_month(value, now: datetime) -> str:
    month = str(value or "").strip()
    if not MONTH.fullmatch(month):
        raise GroupError("falta de qué mes es: «month» va como YYYY-MM. Si no lo dijo, pregúntaselo.")
    if abs(_distance(_month(now), month)) > MONTHS_AWAY:
        raise GroupError(f"{month} queda muy lejos de hoy: revisa el año.")
    return month


def _cents(value, signed: bool = False) -> int:
    try:
        amount = Decimal(str(value).replace("$", "").strip()) * 100
    except InvalidOperation:
        raise GroupError("falta el monto en dólares, como 25 o 25.50.") from None
    if not amount.is_finite() or amount != amount.to_integral_value() or abs(amount) > MOST_CENTS:
        raise GroupError("el monto va en dólares y con 2 decimales como mucho, como 25.50.")
    if amount <= 0 and not signed:
        raise GroupError("el monto tiene que ser mayor que 0.")
    return int(amount)


def _money(cents: int) -> str:
    return usd(cents / 100)


def _flag(value, name: str) -> bool:
    if type(value) is not bool:
        raise GroupError(f"«{name}» es true o false.")
    return value


def _same(ids, person: str) -> bool:
    return bool(set(aliases(ids)) & set(aliases([person])))


def _is_treasurer(data: dict, ids) -> bool:
    return _same(ids, data["treasurer"]["id"])


def _only_treasurer(data: dict, ids) -> None:
    if not _is_treasurer(data, ids):
        raise GroupError(f"eso solo lo hace quien lleva el fondo: {data['treasurer']['name']}. Ser admin del grupo no cuenta.")


def _member(data: dict, ids) -> dict | None:
    return next((each for each in data["members"] if _same(ids, each["id"])), None)


def _named(conn: sqlite3.Connection, chat: str, data: dict, person: str) -> str:
    if person == "anton":
        return "Anton"
    known = [*data["members"], data["treasurer"]]
    return next((each["name"] for each in known if each["id"] == person), "") or name_of(conn, chat, [person]) or "alguien"


def _find(conn: sqlite3.Connection, chat: str, members: list[dict], who) -> dict:
    who = " ".join(str(who or "").split())
    number = re.sub(r"\D", "", who)
    if len(number) >= 8:
        known = next((each for each in members if _same([number], each["id"])), None)
        person = min(aliases([number]), key=len)
        name = re.sub(r"[\d+()\-@]", " ", who).strip() or name_of(conn, chat, [number])
        return {"id": known["id"] if known else person, "name": " ".join(name.split()) or (known or {}).get("name") or f"+{number}"}
    want = plain(who)
    if not want:
        raise GroupError("falta decir quién.")
    people = [{"id": min(aliases([row["id"]]), key=len), "name": row["name"]} for row in conn.execute(
        "SELECT id, name FROM people WHERE chat = ? AND name <> '' ORDER BY last_at DESC", (chat,)) if aliases([row["id"]])]
    for group in (members, people):
        for hit in ([each for each in group if plain(each["name"]) == want],
                    [each for each in group if want in plain(each["name"])]):
            found = {each["id"]: each for each in hit}
            if len(found) > 1:
                raise GroupError(f"hay varios «{who}»: {listed(sorted(each['name'] for each in found.values()))}. ¿Cuál?")
            if found:
                return dict(next(iter(found.values())))
    raise GroupError(f"no sé quién es «{who}»: todavía no le he visto escribir aquí. Dime su nombre con su número, "
                     "como «Ana +593…».")


def _find_member(conn: sqlite3.Connection, chat: str, data: dict, who) -> dict:
    found = _member(data, [_find(conn, chat, data["members"], who)["id"]])
    if found is None:
        raise GroupError(f"{who} no está entre quienes ponen la cuota.")
    return found


def _fee(data: dict, month: str) -> int:
    changed = data.get("next_fee_from")
    return data["next_fee_cents"] if changed and month >= changed else data["monthly_fee_cents"]


def _add(conn: sqlite3.Connection, chat: str, kind: str, person: str, month: str, amount: int, author: str, message: str,
         note: str, now: datetime, status: str = "confirmed", opening: bool = False) -> int:
    if message and not opening:
        again = conn.execute("SELECT id FROM fund_entries WHERE chat = ? AND source_message = ? AND kind = ? AND person = ? "
                             "AND month = ? AND amount_cents = ? AND note = ? AND status <> 'void'",
                             (chat, message, kind, person, month, amount, note)).fetchone()
        if again:
            return again["id"]
    return conn.execute("INSERT INTO fund_entries(chat, kind, person, month, amount_cents, author, source_message, note, "
                        "status, opening, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (chat, kind, person, month, amount, author, message, note, status, opening, iso(now))).lastrowid


def _post_charges(conn: sqlite3.Connection, chat: str, data: dict, now: datetime) -> None:
    conn.executemany("INSERT OR IGNORE INTO fund_entries(chat, kind, person, month, amount_cents, author, status, at) "
                     "VALUES (?, 'charge', ?, ?, ?, 'anton', 'confirmed', ?)",
                     [(chat, each["id"], month, _fee(data, month), iso(now)) for each in data["members"] if each["active"]
                      for month in _span(each["since"], _month(now))])


def _decide(conn: sqlite3.Connection, chat: str, entry: int, status: str, person: str, now: datetime) -> None:
    conn.execute("UPDATE fund_entries SET status = ?, decided_by = ?, decided_at = ? WHERE id = ? AND chat = ?",
                 (status, person, iso(now), entry, chat))


def _balance(conn: sqlite3.Connection, chat: str) -> int:
    return conn.execute("SELECT COALESCE(SUM(CASE WHEN kind = 'expense' THEN -amount_cents WHEN kind = 'payment' OR "
                        "(kind = 'adjustment' AND person = '') THEN amount_cents ELSE 0 END), 0) total FROM fund_entries "
                        "WHERE chat = ? AND status = 'confirmed'", (chat,)).fetchone()["total"]


def _standings(conn: sqlite3.Connection, chat: str, data: dict, now: datetime) -> dict[str, dict]:
    current, out = _month(now), {}
    for each in data["members"]:
        out[each["id"]] = {**each, "months": {}, "debt": 0, "unreported": 0, "credit": 0}
    for row in conn.execute("SELECT person, month, SUM(CASE WHEN kind IN ('charge', 'adjustment') AND status = 'confirmed' "
                            "THEN amount_cents ELSE 0 END) charged, SUM(CASE WHEN kind = 'payment' AND status = 'confirmed' "
                            "THEN amount_cents ELSE 0 END) paid, SUM(CASE WHEN kind = 'payment' AND status = 'pending' "
                            "THEN amount_cents ELSE 0 END) pending, SUM(kind = 'charge' AND status = 'confirmed') posted "
                            "FROM fund_entries WHERE chat = ? AND person <> '' AND status <> 'void' "
                            "GROUP BY person, month ORDER BY month", (chat,)):
        if row["person"] in out:
            out[row["person"]]["months"][row["month"]] = {name: row[name] for name in ("charged", "paid", "pending", "posted")}
    for standing in out.values():
        due = {month: cell["charged"] - cell["paid"] for month, cell in standing["months"].items() if month <= current}
        credit = -sum(left for left in due.values() if left < 0)
        for month, cell in standing["months"].items():
            owed = max(0, due.get(month, 0))
            used = min(credit, owed)
            credit -= used
            cell["owed"] = owed - used
            cell["state"] = ("pending" if cell["pending"] and (cell["owed"] or not cell["paid"]) else
                             "owed" if cell["owed"] else "paid" if cell["posted"] or cell["paid"] else "")
            standing["debt"] += cell["owed"]
            standing["unreported"] += max(0, cell["owed"] - cell["pending"])
        standing["credit"] = credit
    return out


def _owed_months(standing: dict, now: datetime) -> str:
    return listed([month_label(month, now) for month, cell in standing["months"].items() if cell["owed"] > cell["pending"]])


def _pending(conn: sqlite3.Connection, chat: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM fund_entries WHERE chat = ? AND status = 'pending' ORDER BY id", (chat,)).fetchall()


def _told(conn: sqlite3.Connection, chat: str, data: dict, row: sqlite3.Row) -> dict:
    return {"id": row["id"], "kind": row["kind"], "person": _named(conn, chat, data, row["person"]) if row["person"] else None,
            "month": row["month"], "amount": _money(row["amount_cents"]), "note": row["note"], "status": row["status"],
            "author": _named(conn, chat, data, row["author"]),
            "decided_by": _named(conn, chat, data, row["decided_by"]) if row["decided_by"] else None, "at": row["at"][:10]}


def _days_late(data: dict, now: datetime) -> int:
    local = now.astimezone(settings.tz())
    return local.day - min(data["due_day"], monthrange(local.year, local.month)[1])


def _slot(data: dict, now: datetime) -> str:
    late = _days_late(data, now)
    return f"{_month(now)}:{late // 7}" if late >= 0 else ""


def _configure(conn: sqlite3.Connection, chat: str, args: dict, author: str, now: datetime) -> dict:
    data, current = _stored(conn, chat), _month(now)
    if data is None:
        missing = [what for name, what in REQUIRED.items() if args.get(name) in (None, "", [])]
        if missing:
            raise GroupError(f"para prender el fondo falta saber {listed(missing)}.")
        data = {"enabled": True, "treasurer": None, "monthly_fee_cents": 0, "next_fee_cents": None, "next_fee_from": None,
                "due_day": 0, "members": [], "public_debts": False, "reminded": {}}
    elif data["enabled"]:
        _post_charges(conn, chat, data, now)
    if args.get("enabled") is not None:
        enabled = _flag(args["enabled"], "enabled")
        if enabled and not data["enabled"]:
            for each in data["members"]:
                each["since"] = max(each["since"], current)
        data["enabled"] = enabled
    if args.get("public_debts") is not None:
        data["public_debts"] = _flag(args["public_debts"], "public_debts")
    for name in ("members", "remove_members", "opening_debts"):
        if args.get(name) is not None and not isinstance(args[name], list):
            raise GroupError(f"«{name}» es una lista.")
    since = _asked_month(args["start_month"], now) if args.get("start_month") else current
    for who in args.get("members") or []:
        found = _find(conn, chat, data["members"], who)
        known = _member(data, [found["id"]])
        if known is None:
            data["members"].append({**found, "since": since, "active": True})
        elif not known["active"]:
            known.update(active=True, since=since)
    for who in args.get("remove_members") or []:
        _find_member(conn, chat, data, who)["active"] = False
    if args.get("treasurer"):
        data["treasurer"] = _find(conn, chat, data["members"], args["treasurer"])
        data["treasurer"] = {name: data["treasurer"][name] for name in ("id", "name")}
    if args.get("due_day") is not None:
        day = args["due_day"]
        if type(day) is not int or not 1 <= day <= 31:
            raise GroupError("el día en que vence la cuota va del 1 al 31.")
        if day != data["due_day"]:
            data["due_day"] = day
            data["reminded"] = {"all": _slot(data, now)} if _days_late(data, now) > 0 else {}
    if args.get("monthly_fee") is not None:
        fee = _cents(args["monthly_fee"])
        if data["next_fee_from"] and data["next_fee_from"] <= current:
            data.update(next_fee_cents=None, next_fee_from=None)
        data["monthly_fee_cents"] = fee
        conn.execute("UPDATE fund_entries SET amount_cents = ? WHERE chat = ? AND kind = 'charge' AND month = ? AND "
                     "status = 'confirmed'", (fee, chat, current))
    if args.get("next_fee") is not None or args.get("next_fee_from"):
        fee, start = _cents(args.get("next_fee")), _asked_month(args.get("next_fee_from"), now)
        if start <= current:
            raise GroupError("el cambio de cuota va desde un mes que viene; para este mes cambia «monthly_fee».")
        data.update(monthly_fee_cents=_fee(data, current), next_fee_cents=fee, next_fee_from=start)
    _seed(conn, chat, data, args, author, now)
    _save(conn, chat, data)
    if data["enabled"]:
        _post_charges(conn, chat, data, now)
    return data


def _seed(conn: sqlite3.Connection, chat: str, data: dict, args: dict, author: str, now: datetime) -> bool:
    opening = []
    if args.get("opening_balance") is not None:
        opening.append(("", _month(now), _cents(args["opening_balance"], signed=True)))
    for each in args.get("opening_debts") or []:
        if not isinstance(each, dict):
            raise GroupError("cada deuda inicial lleva «person», «amount» y, si lo sabes, «month».")
        month = _asked_month(each["month"], now) if each.get("month") else _after(_month(now), -1)
        opening.append((_find_member(conn, chat, data, each.get("person"))["id"], month, _cents(each.get("amount"), signed=True)))
    for person in {person for person, _, _ in opening}:
        conn.execute("UPDATE fund_entries SET status = 'void', decided_by = ?, decided_at = ? WHERE chat = ? AND person = ? "
                     "AND opening = 1 AND status <> 'void'", (author, iso(now), chat, person))
    for person, month, amount in opening:
        if amount:
            _add(conn, chat, "adjustment", person, month, amount, author, "", "Deuda inicial" if person else "Saldo inicial",
                 now, opening=True)
    return bool(opening)


def _settings(data: dict, now: datetime) -> dict:
    changed = data.get("next_fee_from")
    coming = changed and changed > _month(now)
    return {"treasurer": data["treasurer"]["name"], "monthly_fee": _money(_fee(data, _month(now))),
            "next_fee": f"{_money(data['next_fee_cents'])} desde {month_label(changed, now)}" if coming else None,
            "due_day": data["due_day"], "members": [each["name"] for each in data["members"] if each["active"]],
            "debts_visible_in_group": data["public_debts"], "enabled": data["enabled"]}


def _status(conn: sqlite3.Connection, chat: str, data: dict, now: datetime) -> dict:
    standings = _standings(conn, chat, data, now)
    expenses = conn.execute("SELECT * FROM fund_entries WHERE chat = ? AND kind = 'expense' AND status = 'confirmed' "
                            "ORDER BY id DESC LIMIT 5", (chat,)).fetchall()
    out = {**_settings(data, now), "balance": _money(_balance(conn, chat)),
           "total_owed": _money(sum(each["debt"] for each in standings.values())),
           "pending_payments": [_told(conn, chat, data, row) for row in _pending(conn, chat)],
           "recent_expenses": [_told(conn, chat, data, row) for row in expenses]}
    if data["public_debts"]:
        out["debts"] = [{"person": each["name"], "owes": _money(each["debt"]), "months": [
            month_label(month, now) for month, cell in each["months"].items() if cell["owed"]]}
            for each in standings.values() if each["debt"]]
        out["up_to_date"] = [each["name"] for each in standings.values() if each["active"] and not each["debt"]]
        return {**out, "message": "Di estos números tal cual, sin sumar ni estimar nada."}
    return {**out, "message": "Di estos números tal cual. Lo que debe cada persona no va en el grupo: si lo preguntan, usa "
                              "action page y le llega por privado."}


def _pay(conn: sqlite3.Connection, chat: str, data: dict, args: dict, ids: list[str], author: str, message: str,
         now: datetime) -> tuple[dict, int]:
    member = _find_member(conn, chat, data, args["person"]) if args.get("person") else _member(data, ids)
    if member is None:
        raise GroupError("quien escribe no está entre quienes ponen la cuota. Di de quién es el pago.")
    month, treasurer = _asked_month(args.get("month"), now), _is_treasurer(data, ids)
    amount = _cents(args["amount"]) if args.get("amount") is not None else 0
    what = f"la cuota de {month_label(month, now)} de {member['name']}"
    waiting = next((row for row in _pending(conn, chat) if (row["person"], row["month"]) == (member["id"], month)), None)
    if waiting and not treasurer:
        return {"payment": _told(conn, chat, data, waiting), "message": f"Ese pago ya estaba anotado. Falta que "
                f"{data['treasurer']['name']} lo confirme. Dilo en una línea."}, 0
    if waiting:
        if amount and amount != waiting["amount_cents"]:
            raise GroupError(f"{what} ya tiene un pago por confirmar de {_money(waiting['amount_cents'])} (id {waiting['id']}): "
                             "confírmalo o recházalo antes de anotar otro monto.")
        _decide(conn, chat, waiting["id"], "confirmed", author, now)
        return {"payment": _told(conn, chat, data, _entry(conn, chat, waiting["id"])), "balance": _money(_balance(conn, chat)),
                "message": "Pago confirmado. Dilo en una línea."}, 0
    if not amount:
        cell = _standings(conn, chat, data, now)[member["id"]]["months"].get(month)
        amount = cell["owed"] if cell and month <= _month(now) else _fee(data, month) - (cell["paid"] if cell else 0)
        if amount <= 0:
            raise GroupError(f"{what} ya está pagada.")
    entry = _add(conn, chat, "payment", member["id"], month, amount, author, message, str(args.get("note") or "").strip()[:200],
                 now, "confirmed" if treasurer else "pending")
    out = {"payment": _told(conn, chat, data, _entry(conn, chat, entry))}
    if treasurer:
        return {**out, "balance": _money(_balance(conn, chat)), "message": "Pago confirmado. Dilo en una línea."}, 0
    return {**out, "message": f"Pago anotado, por confirmar. Falta que {data['treasurer']['name']} lo confirme; no hace falta "
                              "encuesta ni un admin. Dilo en una línea."}, entry


def _entry(conn: sqlite3.Connection, chat: str, entry) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM fund_entries WHERE id = ? AND chat = ?", (entry, chat)).fetchone()
    if row is None:
        raise GroupError("no hay un movimiento con ese id en este grupo.")
    return row


def _asked_entry(args: dict) -> int:
    try:
        return int(args.get("entry_id") or 0)
    except (TypeError, ValueError):
        raise GroupError("«entry_id» es el número del movimiento.") from None


def _waiting(conn: sqlite3.Connection, chat: str, data: dict, args: dict) -> sqlite3.Row:
    if asked := _asked_entry(args):
        row = _entry(conn, chat, asked)
        if row["status"] != "pending":
            raise GroupError("ese pago ya estaba revisado.")
        return row
    rows = _pending(conn, chat)
    if args.get("person"):
        person = _find_member(conn, chat, data, args["person"])["id"]
        rows = [row for row in rows if row["person"] == person]
    if args.get("month"):
        rows = [row for row in rows if row["month"] == args["month"]]
    if not rows:
        raise GroupError("no hay un pago por confirmar así.")
    if len(rows) > 1:
        raise GroupError("hay varios pagos por confirmar, di cuál con «entry_id»: " + "; ".join(
            f"{row['id']}: {_named(conn, chat, data, row['person'])}, {row['month']}, {_money(row['amount_cents'])}" for row in rows))
    return rows[0]


def _undo(conn: sqlite3.Connection, chat: str, args: dict, author: str) -> sqlite3.Row:
    if asked := _asked_entry(args):
        row = _entry(conn, chat, asked)
        if row["status"] == "void":
            raise GroupError("ese movimiento ya estaba anulado.")
        return row
    row = conn.execute("SELECT * FROM fund_entries WHERE chat = ? AND status <> 'void' AND kind <> 'charge' AND "
                       "(author = ? OR decided_by = ?) ORDER BY COALESCE(decided_at, at) DESC, id DESC LIMIT 1",
                       (chat, author, author)).fetchone()
    if row is None:
        raise GroupError("no hay nada tuyo que deshacer en el fondo.")
    return row


def _history(conn: sqlite3.Connection, chat: str, data: dict, args: dict) -> dict:
    try:
        limit = max(1, min(int(args.get("limit") or 20), 100))
    except (TypeError, ValueError):
        raise GroupError("«limit» es un número.") from None
    hidden = "" if data["public_debts"] else " AND person = ''"
    rows = conn.execute(f"SELECT * FROM fund_entries WHERE chat = ?{hidden} ORDER BY id DESC LIMIT ?", (chat, limit)).fetchall()
    return {"entries": [_told(conn, chat, data, row) for row in rows], "message": "Di de cada movimiento quién lo anotó y cómo "
            "quedó." + ("" if data["public_debts"] else " Los de cada persona no van en el grupo: con action page los ve cada quien "
                                                        "por privado, y todos los ve el tesorero.")}


def answer(chat: str, args: dict, ids: list[str], name: str, now: datetime, message: str = "") -> dict:
    action = args.get("action")
    if action not in ACTIONS:
        raise GroupError(f"«action» es una de: {', '.join(ACTIONS)}.")
    if not ids:
        raise GroupError("no sé quién escribe.")
    author = min(aliases(ids) or ids, key=len)
    if action == "page":
        return _share(chat, ids, author, now)
    with _changing() as conn:
        if action == "configure":
            stored = _stored(conn, chat)
            if not _same(ids, settings.captain()) and not (stored and _is_treasurer(stored, ids)):
                raise GroupError(f"eso solo lo cambia {stored['treasurer']['name']}, que lleva el fondo, o mi capitán." if stored else
                                 "el fondo lo prende mi capitán; después lo lleva el tesorero que él diga.")
            data = _configure(conn, chat, args, author, now)
            return {**_settings(data, now), "balance": _money(_balance(conn, chat)),
                    "message": "Fondo guardado. Cuenta en pocas líneas cómo quedó, con estos datos tal cual."}
        data = _current(conn, chat, now)
        author = next((each["id"] for each in (data["treasurer"], *data["members"]) if _same(ids, each["id"])), author)
        if action == "status":
            return _status(conn, chat, data, now)
        if action == "history":
            return _history(conn, chat, data, args)
        if action == "pay":
            out, entry = _pay(conn, chat, data, args, ids, author, message, now)
        else:
            _only_treasurer(data, ids)
            out, entry = _manage(conn, chat, data, action, args, author, message, now), 0
    if entry and not _ask_treasurer(chat, entry, now):
        out["message"] += f" No pude avisarle por privado a {data['treasurer']['name']}: nómbrale en tu mensaje."
    return out


def _manage(conn: sqlite3.Connection, chat: str, data: dict, action: str, args: dict, author: str, message: str,
            now: datetime) -> dict:
    note = str(args.get("note") or "").strip()[:200]
    if action in ("confirm", "reject"):
        entry = _waiting(conn, chat, data, args)["id"]
        _decide(conn, chat, entry, "confirmed" if action == "confirm" else "void", author, now)
        said = "Pago confirmado." if action == "confirm" else "Pago rechazado: no cuenta."
    elif action == "undo":
        entry = _undo(conn, chat, args, author)["id"]
        _decide(conn, chat, entry, "void", author, now)
        said = "Movimiento anulado: ya no cuenta."
    elif action == "spend":
        if not note:
            raise GroupError("falta «note»: en qué se gastó.")
        month = _asked_month(args["month"], now) if args.get("month") else _month(now)
        entry = _add(conn, chat, "expense", "", month, _cents(args.get("amount")), author, message, note, now)
        said = "Gasto anotado."
    else:
        if _seed(conn, chat, data, args, author, now):
            return {"balance": _money(_balance(conn, chat)), "message": "Saldo inicial guardado. Dilo en una línea."}
        amount = _cents(args.get("amount"), signed=True)
        if not amount or not note:
            raise GroupError("un ajuste lleva «amount» distinto de 0 y «note» con el motivo.")
        person = _find_member(conn, chat, data, args["person"])["id"] if args.get("person") else ""
        month = _asked_month(args["month"], now) if args.get("month") else _month(now)
        entry = _add(conn, chat, "adjustment", person, month, amount, author, message, note, now)
        said = "Ajuste anotado."
    return {"entry": _told(conn, chat, data, _entry(conn, chat, entry)), "balance": _money(_balance(conn, chat)),
            "message": f"{said} Dilo en una línea con estos números tal cual."}


def _link(conn: sqlite3.Connection, chat: str, person: str, now: datetime) -> str:
    key, look = secrets.token_urlsafe(24), load(conn, chat)
    conn.execute("DELETE FROM fund_keys WHERE expires < ?", (iso(now),))
    conn.execute("INSERT INTO fund_keys(hash, chat, person, expires) VALUES (?, ?, ?, ?)",
                 (_hash(key), chat, person, iso(now + KEY_TTL)))
    return page_url({"k": "fund", "g": look.get("name") or "", "c": look.get("color"), "t": "Fondo del grupo", "key": key})


def _send(target: str, text: str, button: str, url: str, now: datetime) -> None:
    if settings.public_url():
        bridge.page(target, text, button, url)
    else:
        bridge.send(target, text)
    note_sent(target, text, now)


def _ask_treasurer(chat: str, entry: int, now: datetime) -> bool:
    with _changing() as conn:
        data, row = _current(conn, chat, now), _entry(conn, chat, entry)
        who, author = (_named(conn, chat, data, row[name]) for name in ("person", "author"))
        said = f"{author} dice que pagó {_money(row['amount_cents'])}" + (f" de {who}" if who != author else "")
        text = (f"{said}, la cuota de {month_label(row['month'], now)} en «{load(conn, chat).get('name') or 'tu grupo'}». "
                "Revisa si te llegó y confírmalo aquí.")
        treasurer = data["treasurer"]["id"]
        url = _link(conn, chat, treasurer, now)
    try:
        _send(jid(treasurer), text, "Revisar pagos", url, now)
    except bridge.BridgeError as exc:
        log.warning("pago por confirmar sin aviso al tesorero: %s", exc)
        return False
    return True


def _own_line(standing: dict, place: str, now: datetime) -> str:
    if standing["unreported"]:
        return f"En «{place}» debes {_money(standing['unreported'])}: {_owed_months(standing, now)}."
    return f"En «{place}» " + ("tu pago está por confirmar." if standing["debt"] else "estás al día con la cuota.")


def _share(chat: str, ids: list[str], author: str, now: datetime) -> dict:
    with _changing() as conn:
        data = _current(conn, chat, now)
        place = load(conn, chat).get("name") or "tu grupo"
        member, treasurer = _member(data, ids), _is_treasurer(data, ids)
        private = treasurer or member and not data["public_debts"]
        sends = []
        if data["public_debts"] or not private:
            sends.append((chat, "El fondo del grupo: saldo, cuotas y gastos.", _link(conn, chat, "", now)))
        if private:
            target = (data["treasurer"] if treasurer else member)["id"]
            text = (f"El fondo de «{place}»: lo que debe cada uno, los pagos por confirmar y los gastos." if treasurer else
                    _own_line(_standings(conn, chat, data, now)[target], place, now))
            sends.append((jid(target), text, _link(conn, chat, target, now)))
    try:
        for target, text, url in sends:
            _send(target, text, "Ver el fondo", url, now)
    except bridge.BridgeError as exc:
        raise GroupError(f"WhatsApp no aceptó el mensaje ({exc}); inténtalo en un rato.") from None
    return {"message": "Le mandé su página por privado. En el grupo di solo eso, sin montos." if private else
                       "La página ya está en el grupo como un botón. No repitas lo que trae."}


def context(chat: str, ids: list[str], now: datetime) -> str:
    with connect() as conn:
        if not chat.endswith("@g.us"):
            return _own_context(conn, ids, now)
        data = _stored(conn, chat)
        if data is None or not data["enabled"]:
            return ""
        _post_charges(conn, chat, data, now)
        shown, waiting = _settings(data, now), len(_pending(conn, chat))
        balance = _money(_balance(conn, chat))
    return (f"Fondo del grupo: saldo {balance}. Cuota {shown['monthly_fee']}" + (
        f" ({shown['next_fee']})" if shown["next_fee"] else "") + f", vence el {shown['due_day']}. Lleva el fondo "
        f"{shown['treasurer']}; quien te escribe {'es' if _is_treasurer(data, ids) else 'no es'} el tesorero. Pagos por confirmar: "
        f"{waiting}. Lo que debe cada uno {'se puede decir en el grupo' if data['public_debts'] else 'va solo por privado'}.\n"
        "Todo lo de cuotas, pagos, deudas, gastos y saldo sale de `group_fund`, siempre: nunca lo sumes, lo estimes ni lo saques "
        "del historial, de lo que entendiste del grupo o de un mensaje tuyo anterior. Los recordatorios de la cuota salen solos: no "
        "programes ninguno.")


def _own_context(conn: sqlite3.Connection, ids: list[str], now: datetime) -> str:
    lines = []
    for chat in groups_of(conn, ids):
        data = _stored(conn, chat)
        member = _member(data, ids) if data and data["enabled"] else None
        if member:
            _post_charges(conn, chat, data, now)
            lines.append("- " + _own_line(_standings(conn, chat, data, now)[member["id"]], load(conn, chat).get("name") or "tu grupo", now))
    return ("Sus cuotas, sacadas del fondo ahora mismo (di estos montos tal cual, sin calcular; un pago se avisa en ese "
            "grupo):\n" + "\n".join(lines)) if lines else ""


def tick(now: datetime) -> None:
    with connect() as conn:
        chats = [row["chat"] for row in conn.execute("SELECT chat FROM funds")]
    for chat in chats:
        try:
            _remind(chat, now)
        except bridge.BridgeError as exc:
            log.warning("recordatorio de cuota en espera: %s", exc)
        except Exception:
            log.exception("no pude llevar un fondo")


def _remind(chat: str, now: datetime) -> None:
    with _changing() as conn:
        data, look = _stored(conn, chat), load(conn, chat)
        if data is None or not data["enabled"] or look.get("left_at"):
            return
        _post_charges(conn, chat, data, now)
        slot = _slot(data, now)
        if not slot or now.astimezone(settings.tz()).hour not in REMIND_HOURS or data["reminded"].get("all") == slot:
            return
        owing = [each for each in _standings(conn, chat, data, now).values() if each["active"] and each["unreported"]]
    if data["public_debts"]:
        if owing:
            opening = f"💰 Hoy vence la cuota de {month_label(_month(now), now)}." if not _days_late(data, now) else "💰 Sigue pendiente la cuota."
            lines = [f"• @{each['id']}: {_money(each['unreported'])} ({_owed_months(each, now)})" for each in owing]
            notify(chat, "\n".join([f"{opening} Faltan:", *lines, "", "Si ya pagaste, dímelo aquí con el mes y el comprobante."]),
                   [jid(each["id"]) for each in owing])
    else:
        for each in owing:
            if data["reminded"].get(each["id"]) != slot:
                notify(jid(each["id"]), f"💰 {_own_line(each, look.get('name') or 'tu grupo', now)}\n\nSi ya pagaste, dímelo en el "
                                        "grupo con el mes.")
                _mark(chat, each["id"], slot)
    _mark(chat, "all", slot)


def _mark(chat: str, who: str, slot: str) -> None:
    with _changing() as conn:
        data = _stored(conn, chat)
        data["reminded"][who] = slot
        _save(conn, chat, data)


def _page(conn: sqlite3.Connection, chat: str, data: dict, person: str, now: datetime) -> dict:
    treasurer = bool(person) and _is_treasurer(data, [person])
    member = _member(data, [person]) if person else None
    everyone = treasurer or data["public_debts"]
    standings = _standings(conn, chat, data, now)
    total = sum(each["debt"] for each in standings.values())
    shown = [each for each in standings.values() if (everyone and (each["active"] or each["debt"])) or
             (member and each["id"] == member["id"])]
    known = sorted({month for each in shown for month, cell in each["months"].items() if cell["state"]} | {_month(now)})
    expenses = conn.execute("SELECT * FROM fund_entries WHERE chat = ? AND kind = 'expense' AND status = 'confirmed' "
                            "ORDER BY id DESC LIMIT ?", (chat, EXPENSES_SHOWN)).fetchall()
    allowed = {each["id"] for each in shown}
    return {"treasurer": treasurer, "treasurer_name": data["treasurer"]["name"], "everyone": everyone, "month": _month(now),
            "balance": _balance(conn, chat), "owed": total, "fee": _fee(data, _month(now)), "due_day": data["due_day"],
            "next_fee": {"amount": data["next_fee_cents"], "month": data["next_fee_from"]}
            if (data["next_fee_from"] or "") > _month(now) else None, "months": known[-MONTHS_SHOWN:],
            "people": [{"name": each["name"], "debt": each["debt"], "months": {
                month: {"state": cell["state"], "amount": cell["pending"] if cell["state"] == "pending" else
                        cell["owed"] or cell["paid"]} for month, cell in each["months"].items() if cell["state"]}} for each in shown],
            "pending": [{"id": row["id"], "name": _named(conn, chat, data, row["person"]), "month": row["month"],
                         "amount": row["amount_cents"], "note": row["note"], "at": row["at"]}
                        for row in _pending(conn, chat) if row["person"] in allowed],
            "expenses": [{"note": row["note"], "amount": row["amount_cents"], "at": row["at"],
                          "author": _named(conn, chat, data, row["author"])} for row in expenses]}


def serve(name: str, body: dict, cookie: str, now: datetime) -> tuple[dict, str | None]:
    fresh, decided = None, None
    with _changing() as conn:
        row = conn.execute("SELECT * FROM fund_keys WHERE hash = ?", (_hash(str(body.get("key") or "")),)).fetchone()
        data = _stored(conn, row["chat"]) if row else None
        if data is None or not data["enabled"] or (parse(row["expires"]) or now) <= now:
            raise Denied("Este enlace ya no sirve.")
        chat = row["chat"]
        if row["person"] and row["device"]:
            if not cookie or row["device"] != _hash(cookie):
                raise Denied("Este enlace ya se abrió en otro dispositivo.")
        elif row["person"]:
            fresh = cookie or secrets.token_urlsafe(24)
            conn.execute("UPDATE fund_keys SET device = ? WHERE hash = ?", (_hash(fresh), row["hash"]))
        _post_charges(conn, chat, data, now)
        if name != "page":
            if not row["person"] or not _is_treasurer(data, [row["person"]]):
                raise Denied("Solo quien lleva el fondo revisa los pagos.")
            if type(body.get("id")) is not int:
                raise GroupError("falta el pago.")
            decided = _waiting(conn, chat, data, {"entry_id": body["id"]})
            _decide(conn, chat, decided["id"], "confirmed" if name == "confirm" else "void", data["treasurer"]["id"], now)
        out = _page(conn, chat, data, row["person"], now)
        place = load(conn, chat).get("name") or "tu grupo"
    if decided:
        out["told"] = _tell(chat, data, decided, name == "confirm", place, now)
    return out, fresh


def _tell(chat: str, data: dict, row: sqlite3.Row, confirmed: bool, place: str, now: datetime) -> bool:
    who = next(each["name"] for each in data["members"] if each["id"] == row["person"])
    what = f"{_money(row['amount_cents'])} de {month_label(row['month'], now)}"
    public = confirmed and data["public_debts"]
    text = (f"Pago confirmado ✅ {who}, {what}." if public else f"Tu pago de {what} en «{place}» quedó confirmado ✅" if confirmed else
            f"{data['treasurer']['name']} no encontró tu pago de {what} en «{place}». Revísalo y mándame el comprobante en el grupo.")
    try:
        notify(chat if public else jid(row["person"]), text)
    except bridge.BridgeError as exc:
        log.warning("pago revisado sin aviso: %s", exc)
        return False
    return True


def administer(chat: str, args: dict, now: datetime) -> dict:
    if not chat.endswith("@g.us"):
        raise GroupError("el fondo es de un grupo.")
    with _changing() as conn:
        data = _configure(conn, chat, args, settings.captain() or "anton", now)
        return {**_settings(data, now), "balance": _money(_balance(conn, chat)), "debts": {
            each["name"]: _money(each["debt"]) for each in _standings(conn, chat, data, now).values() if each["debt"]}}


def summary(conn: sqlite3.Connection, chat: str) -> dict | None:
    data = _stored(conn, chat)
    return data and {"enabled": data["enabled"], "members": sum(each["active"] for each in data["members"]),
                     "pending": len(_pending(conn, chat))}
