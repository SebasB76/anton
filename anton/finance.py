from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from . import agent, bank, bridge, group, ideas, money, settings
from .group import GroupError
from .money import DAY, Move, Picture, midnight, month_start, week_start
from .store import MONTHS, WEEKDAYS, aliases, connect, iso, load, name_of, note_sent, own_ids, parse, plain
from .wording import WHERE, count, early, listed, month_name, payday_name, short_date, some, usd

log = logging.getLogger("anton")

GROUP_NAMES = {"finance", "finances", "finanzas", "finanza", "plata", "gastos", "mis finanzas", "mis gastos", "mi plata",
               "dinero", "bolsillos", "presupuesto"}
TOOLS_HERE = ("finance", "group_remind")
ASKS_FOR_A_THREAD = re.compile(r"\bhilos?\b|\bt3|\bclaude code\b|\bcodex\b")
ARTICLE = re.compile(r"^(?:(?:en|de|el|la|los|las|un|una)\s+)+(?=\S)", re.I)
SPENT_WITH = {"cash": money.TOLD_CASH, "bank": money.TOLD_BANK}
LONGEST_AGO = 60
PLANS = ("ideas", "plans", "accept", "dismiss", "goal", "limit", "drop", "quit")
AGREED = ("plans", "goal", "limit", "drop", "quit")
PREFERENCES = ("payday", "hide_forecast", "show_forecast")
ONE_MOVE = ("delete_move", "restore_move", "confirm_move")
SAY_IT = "Dilo así, sin agregar números ni consejos."
SAY_IT_ONCE = ("Dilo así, sin agregar números ni consejos. Si esta persona pidió varios cambios, haz primero todas las llamadas y di solo la "
               "última «respuesta»: ya los junta todos.")
FURTHEST_PAYDAY = 62
FURTHEST_PLAN = 366
MAX_MAIL_BODY = 2 * 1024 * 1024
TICKET_TTL = timedelta(days=1)
DEVICE_TTL = timedelta(days=30)
MAIL_KEY_TTL = timedelta(days=3650)
NOTE_TTL = timedelta(hours=12)
FRESH = timedelta(hours=36)
MAILS_PER_ASK = 100
SILENT_AFTER = timedelta(days=2)
QUIET_AFTER = timedelta(days=10)
SORT_AGAIN = 3600
SORT_AT_ONCE = 60
COOKIE = "anton_finance"
CATEGORIES = [*bank.CATEGORIES, money.SAVED]

ASK, IDEA, HOLD = "ask:", "idea:", "hold:"
YES_COUNT_IT, NO_DELETE_IT = "Sí, cuéntalo", "No, bórralo"
SOMETHING_ELSE = "Otra cosa"
ASKED = ["Comida fuera", "Café y snacks", "Supermercado", "Transporte", "Universidad", "Salud", "Ocio", "Compras", "Casa",
         SOMETHING_ELSE]
SORT = ("Ordenas comercios de Ecuador por el nombre con que salen en un aviso del banco. Te llega un objeto JSON de número a "
        "nombre. Responde solo un objeto JSON de número a categoría. Categorías: {categories}. Si el nombre no dice qué "
        "venden, usa Otros.")
ASK_BALANCE = ("¿Cuánto tienes ahora en el banco?\n"
               "Dímelo una vez y desde ahí llevo yo la cuenta: te digo tu saldo con cada movimiento.")
KEEPING_BALANCE = "Desde aquí sumo y resto cada aviso. Si un día no cuadra con tu banco, dime cuánto tienes."

HELLO = ("Hola, soy Anton. Aquí llevo tus cuentas sin que anotes nada.\n"
         "Conecta los avisos de tu banco desde una compu. Toma 3 minutos y es una sola vez.")
NO_MAIL = ("No encontré avisos de tu banco en ese Gmail.\n"
           "Préndelos en la app de tu banco con esa dirección.\n"
           "Leo el primero apenas llegue.")
UNREADABLE = ("No pude leer {count} de tu banco: su formato es nuevo para mí.\n"
              "Cópialo en la página y envíaselo a quien me programa. No lleva tus datos.")
SILENT = ("Hace 2 días que no recibo los avisos de tu banco.\nConéctalos otra vez para seguir al día.")
QUIET = ("Hace {days} días que tu banco no manda avisos.\nRevisa en su app que sigan prendidos: sin ellos no veo tus gastos.")
CROWD = "Hay alguien más en el grupo, así que aquí ya no hablo de tu plata. Cuando volvamos a ser 2, sigo."
NEW_LINK = "Aquí tienes un enlace nuevo. Dura 24 horas y se abre en un solo dispositivo."
NOT_HERE = ("De tu plata hablo solo en tu grupo de finanzas. Escríbeme ahí.\n"
            "Si todavía no lo tienes, crea un grupo llamado «Finanzas» solo contigo y conmigo, y empiezo.")
STOPPED = "Borré tus movimientos y dejé de leer los avisos de tu banco."


class Denied(Exception):
    pass


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


@contextmanager
def _changing():
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def on(chat: str) -> bool:
    with connect() as conn:
        return _data(conn, chat) is not None


def _data(conn: sqlite3.Connection, chat: str) -> dict | None:
    row = conn.execute("SELECT data FROM finance WHERE chat = ?", (chat,)).fetchone()
    return json.loads(row["data"]) if row else None


def _save(conn: sqlite3.Connection, chat: str, data: dict) -> None:
    conn.execute("INSERT INTO finance(chat, data) VALUES (?, ?) ON CONFLICT(chat) DO UPDATE SET data = excluded.data",
                 (chat, json.dumps(data, ensure_ascii=False)))


def _new_key(conn: sqlite3.Connection, chat: str, kind: str, now: datetime, ttl: timedelta, tab: str = "") -> str:
    key = secrets.token_urlsafe(24)
    conn.execute("DELETE FROM finance_keys WHERE expires < ?", (iso(now - DEVICE_TTL),))
    conn.execute("INSERT INTO finance_keys(hash, chat, kind, tab, expires) VALUES (?, ?, ?, ?, ?)",
                 (_hash(key), chat, kind, tab, iso(now + ttl)))
    return key


def _key(conn: sqlite3.Connection, key: str, kind: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM finance_keys WHERE hash = ? AND kind = ?", (_hash(str(key or "")), kind)).fetchone()
    if row is None or _data(conn, row["chat"]) is None:
        raise Denied("Este enlace ya no sirve. Pídele a Anton uno nuevo en el grupo.")
    return row


def _live(row: sqlite3.Row, now: datetime) -> bool:
    return (parse(row["expires"]) or now) > now


def strangers(chat: str, owner: list[str]) -> int | None:
    people = bridge.group(chat).get("participants")
    if not people:
        return None
    ours = set(aliases(owner)) | own_ids()
    return sum(1 for p in people if not ours & set(aliases([p.get("id"), p.get("phone"), p.get("lid")])))


def _check_alone(chat: str, owner: list[str]) -> None:
    others = strangers(chat, owner)
    if others is None:
        raise GroupError("WhatsApp no me dijo quién está en este grupo; inténtalo en un rato.")
    if others:
        raise GroupError("aquí hay más gente: las finanzas van en un grupo donde solo estén esa persona y tú. Que cree "
                         "uno llamado «Finanzas» y te agregue.")


def note(chat: str, text: str, now: datetime, button: str = "", tab: str = "") -> None:
    with connect() as conn:
        conn.execute("INSERT INTO finance_notes(chat, text, button, tab, at) VALUES (?, ?, ?, ?, ?)",
                     (chat, text, button, tab, iso(now)))


def ask_to_connect(chat: str, text: str, now: datetime) -> None:
    note(chat, text, now, "Conectar correos", "connect")


def fits(chat: str, ids: list[str]) -> bool:
    with connect() as conn:
        name = load(conn, chat).get("name")
        if not (plain(name) in GROUP_NAMES or plain(name).startswith("finan")) or _data(conn, chat) is not None:
            return False
    return strangers(chat, ids) == 0


def start(chat: str, ids: list[str], name: str, now: datetime) -> None:
    if not settings.public_url():
        raise GroupError("no tengo dirección pública para mis páginas (ANTON_PUBLIC_URL).")
    _check_alone(chat, ids)
    with connect() as conn:
        _save(conn, chat, {"owner": aliases(ids), "name": name or name_of(conn, chat, ids), "since": iso(now),
                           "fixes": {"ignored": [], "categories": {}}})
    ask_to_connect(chat, HELLO, now)


def stop(chat: str) -> None:
    with connect() as conn:
        if _data(conn, chat) is None:
            return
        for table in ("finance", "finance_keys", "finance_mails", "finance_moves", "finance_notes"):
            conn.execute(f"DELETE FROM {table} WHERE chat = ?", (chat,))
        conn.execute("INSERT INTO messages_fts(messages_fts, rowid, text, name) SELECT 'delete', id, text, name "
                     "FROM messages WHERE chat = ?", (chat,))
        conn.execute("DELETE FROM messages WHERE chat = ?", (chat,))


def _moves(conn: sqlite3.Connection, chat: str) -> list[Move]:
    return [Move(r["id"], parse(r["at"]), r["kind"], r["amount"], r["label"], r["category"], bool(r["person"]),
                 bool(r["salary"]), r["via"], r["balance"], r["ref"], bool(r["exact"]))
            for r in conn.execute("SELECT * FROM finance_moves WHERE chat = ? ORDER BY at", (chat,))]


def picture(conn: sqlite3.Connection, chat: str, data: dict, now: datetime) -> Picture:
    stated = data.get("stated")
    cash = data.get("cash")
    return Picture(_moves(conn, chat), now, settings.tz(), {
        **data["fixes"], **{name: data.get(name) for name in ("learned", "unsure", "payday", "hide_forecast")}},
                   (parse(stated["at"]), stated["amount"]) if stated else None,
                   (parse(cash["at"]), cash["amount"]) if cash else None)


def receive(key: str, body: dict, now: datetime) -> dict:
    with _changing() as conn:
        row = _key(conn, key, "mail")
        chat, data = row["chat"], _data(conn, row["chat"])
        if not row["used"]:
            conn.execute("DELETE FROM finance_keys WHERE chat = ? AND kind = 'mail' AND hash <> ?", (chat, row["hash"]))
            conn.execute("UPDATE finance_keys SET used = ? WHERE hash = ?", (iso(now), row["hash"]))
        fresh, resent = [], False
        for mail in [m for m in body.get("mails") or [] if isinstance(m, dict)][:100]:
            known, move = _take(conn, chat, data, mail, now)
            resent = resent or known
            if move and not known and data.get("synced") and now - move.at < FRESH:
                fresh.append(move.id)
        again = [] if resent else _read_by_older(conn, chat)
        skipped = body.get("skipped")
        data.update(mail_at=iso(now), silent=False,
                    skipped=data.get("skipped", 0) + (skipped if type(skipped) is int and 0 < skipped < 1000 else 0))
        first = bool(body.get("done")) and not data.get("synced")
        if first:
            data["synced"] = iso(now)
        said = None
        if first or (data.get("synced") and not data.get("introduced")):
            said = _introduce(conn, chat, data, now)
        elif fresh:
            data["news"] = [*data.get("news", []), *fresh]
        if fresh:
            data["quiet"] = False
        _save(conn, chat, data)
    if said:
        note(chat, said[0], now, *said[1:])
    return {"ok": True, "again": again}


def _read_by_older(conn: sqlite3.Connection, chat: str) -> list[str]:
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM finance_mails WHERE chat = ? AND reader < ? AND asked < ? ORDER BY at DESC LIMIT ?",
        (chat, bank.READER, bank.READER, MAILS_PER_ASK))]
    conn.executemany("UPDATE finance_mails SET asked = ? WHERE chat = ? AND id = ?",
                     [(bank.READER, chat, mail_id) for mail_id in ids])
    return ids


def _take(conn: sqlite3.Connection, chat: str, data: dict, mail: dict, now: datetime) -> tuple[bool, Move | None]:
    mail_id = str(mail.get("id") or "")[:64]
    row = conn.execute("SELECT reader FROM finance_mails WHERE chat = ? AND id = ?", (chat, mail_id)).fetchone()
    known = row is not None
    if not mail_id or known and row["reader"] >= bank.READER:
        return known, None
    try:
        sent = min(datetime.fromtimestamp(float(mail.get("at") or 0) / 1000, timezone.utc), now)
    except (TypeError, ValueError, OverflowError, OSError):
        return known, None
    try:
        result, read = bank.read(str(mail.get("subject") or "")[:300], str(mail.get("body") or "")[:60_000], sent,
                                 settings.tz())
    except Exception as exc:
        log.error("un aviso del banco no se pudo leer (%s)", exc.__class__.__name__)
        result, read = "error", {}
    conn.execute("INSERT OR REPLACE INTO finance_mails(chat, id, at, result, shape, reader) VALUES (?, ?, ?, ?, ?, ?)",
                 (chat, mail_id, iso(sent), result, read.get("shape", ""), bank.READER))
    if result != "move":
        if mail_id not in data["fixes"].get("confirmed", []):
            conn.execute("DELETE FROM finance_moves WHERE chat = ? AND id = ?", (chat, mail_id))
        return known, None
    conn.execute("DELETE FROM finance_moves WHERE chat = ? AND id = ?", (chat, mail_id))
    unsure = data.setdefault("unsure", {})
    unsure.pop(mail_id, None)
    if read["other"]:
        unsure[mail_id] = read["other"]
    move = Move(mail_id, read["at"], read["kind"], read["amount"], read["label"], read["category"], read["person"],
                read["salary"], read["via"], read["balance"], read["ref"], read["exact"])
    conn.execute("INSERT INTO finance_moves VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (chat, move.id, iso(move.at), move.kind, move.amount, move.label, move.category, move.person,
                  move.salary, move.via, move.balance, move.ref, move.exact))
    return known, move


def _new_shops(conn: sqlite3.Connection, chat: str, data: dict) -> list[str]:
    known = {*data["fixes"]["categories"], *data.get("learned", {}), *money.UNNAMED}
    rows = conn.execute("SELECT DISTINCT label FROM finance_moves WHERE chat = ? AND kind = 'spend' AND person = 0 AND "
                        "category = 'Otros' AND via NOT LIKE 'told%' ORDER BY label", (chat,))
    return [r["label"] for r in rows if r["label"] not in known and not bank.sounds_like_a_person(r["label"])]


_sorting = threading.Lock()
_sort_after = 0.0


def sort_shops(ask) -> None:
    if time.monotonic() < _sort_after or _sorting.locked():
        return
    with connect() as conn:
        synced = [(r["chat"], data) for r in conn.execute("SELECT chat, data FROM finance").fetchall()
                  if (data := json.loads(r["data"])).get("synced")]
        waiting = {chat: shops[:SORT_AT_ONCE] for chat, data in synced if (shops := _new_shops(conn, chat, data))}
    if waiting:
        _sorting.acquire()
        threading.Thread(target=_sort_shops, args=(ask, waiting), name="anton-shops", daemon=True).start()


def _sort_shops(ask, waiting: dict[str, list[str]]) -> None:
    global _sort_after
    try:
        for chat, shops in waiting.items():
            _learn(chat, _sorted_by_model(ask, shops))
    except Exception as exc:
        _sort_after = time.monotonic() + SORT_AGAIN
        log.warning("comercios sin ordenar (%s)", exc.__class__.__name__)
    finally:
        _sorting.release()


def _sorted_by_model(ask, shops: list[str]) -> dict[str, str]:
    choices = [c for c in bank.CATEGORIES if c != "Transferencias"]
    said = ask([{"role": "system", "content": SORT.format(categories=", ".join(choices))},
                {"role": "user", "content": json.dumps(dict(enumerate(shops, 1)), ensure_ascii=False)}],
               timeout=90, purpose="ordenar comercios").text
    found = json.loads(said[said.index("{"):said.rindex("}") + 1])
    named = {plain(c): c for c in choices}
    return {shop: named.get(plain(found.get(str(n))), "Otros") for n, shop in enumerate(shops, 1)}


def _learn(chat: str, categories: dict[str, str]) -> None:
    with _changing() as conn:
        data = _data(conn, chat)
        if data is not None:
            data["learned"] = {**data.get("learned", {}), **categories}
            _save(conn, chat, data)


def month_line(p: Picture) -> str:
    month = p.month()
    closed = month.end <= p.now
    text = f"En {month_name(month.start)} {'gastaste' if closed else 'llevas gastados'} *{usd(round(month.spent))}*"
    if not month.same_days:
        return f"{text}."
    extra, before = round(month.spent - month.same_days), f"en {month_name(month.before)}{'' if closed else ' a esta fecha'}"
    if abs(extra) < max(3, month.same_days * 0.05):
        return f"{text}, casi lo mismo que {before}."
    return f"{text}, {usd(abs(extra))} {'más' if extra > 0 else 'menos'} que {before}."


def noticed(p: Picture) -> list[dict]:
    if not p.moves:
        return []
    since, groups, senders, found = p.now - 30 * DAY, defaultdict(list), defaultdict(list), []
    period = f"desde el {short_date(p.moves[0].at)}" if p.moves[0].at > since else "en 30 días"
    for m in p.spends(since, p.now + DAY):
        groups[m.label].append(m)
    for m in p.moves:
        if m.kind == "in" and m.person and not m.canceled and not m.settles and m.at >= since:
            senders[m.label].append(m)

    def note(weight: float, kind: str, text: str, **more) -> None:
        found.append((weight, {"kind": kind, "text": text, **more}))

    def total(moves: list[Move]) -> float:
        return sum(p.cost(m) for m in moves)

    people = [g for g in groups.values() if g[0].person and len(g) > 1]
    if people:
        top = max(people, key=total)
        note(total(top), "person", f"Le pasaste *{usd(round(total(top)))}* a {top[0].name} {period}, en "
                                   f"{len(top)} transferencias.", label=top[0].label)
    month = p.month()
    if month.same_days is not None and month.end > p.now:
        latest, earlier = dict(p.by_category(month.start, month.end)), dict(p.by_category(month.before, month.cut))
        changes = {c: latest[c] - earlier.get(c, 0) for c in {*latest} - {money.CASH, "Otros", "Transferencias"}}
        category = max(changes, key=lambda c: abs(changes[c]), default="")
        if category and abs(changes[category]) >= max(8, 0.3 * earlier.get(category, 0)):
            where, change = WHERE[category], changes[category]
            compared = f"{usd(round(abs(change)))} {'más' if change > 0 else 'menos'} que en {month_name(month.before)} a esta fecha" \
                if earlier.get(category) else f"y en {month_name(month.before)} a esta fecha, nada"
            note(1.5 * abs(change), "category", f"{where[0].upper()}{where[1:]} llevas *{usd(round(latest[category]))}*"
                 f"{', ' if earlier.get(category) else ' '}{compared}.", category=category)
    habits = [g for g in groups.values() if len(g) > 3 and not g[0].person and g[0].label not in money.UNNAMED
              and g[0].label not in p.fixed_labels and g[0].category != "Transferencias"]
    if habits:
        top = max(habits, key=lambda g: (len(g), total(g)))
        note(total(top), "habit", f"Pagaste {len(top)} veces en {top[0].label} {period}: *{usd(round(total(top)))}*.",
             label=top[0].label, category=top[0].category)
    days = p.weekdays()
    if days:
        others = days.pop()
        top = days.index(max(days))
        if days[top] >= max(5, 1.5 * others):
            name = WEEKDAYS[top] + ("s" if WEEKDAYS[top][-1] == "o" else "")
            note(4 * (days[top] - others), "weekday", f"Los {name} gastas más: unos *{usd(round(days[top]))}*. En un día "
                                                     f"normal, unos {usd(round(others))}.", day=top)
    sent = [g for g in senders.values() if len(g) > 1 and not (p.payday and g[0].label == p.payday.label)]
    if sent:
        top = max(sent, key=lambda g: sum(m.amount for m in g))
        amount = sum(m.amount for m in top)
        note(amount / 10, "sender", f"{top[0].name} te mandó *{usd(round(amount))}* {period}, en {len(top)} "
                                   "transferencias.", label=top[0].label)
    for each in p.passing:
        if each.receiver and each.sender.at >= since:
            note(each.sender.amount / 20, "through", f"Lo que te llega de {each.sender.name} se lo pasas a "
                 f"{each.receiver.name}: no lo cuento como tuyo.", label=each.sender.label)
    if len(p.spans) > 2:
        note(p.cash_per_day * 7 / 2, "cash", f"En efectivo se te van unos *{usd(round(p.cash_per_day * 7))}* por semana.")
    return [item for _, item in sorted(found, key=lambda each: -each[0])]


def _short(p: Picture, cause: str = "") -> str:
    if p.free <= 0 and p.balance is None:
        return f"Ya gastaste *{usd(round(-p.free))}* más que tu último {p.payday.name}{cause}."
    if p.free <= 0 and p.bills:
        return f"Te faltan *{usd(max(1, round(-p.free)))}* para los pagos fijos que vienen{cause}."
    if p.free <= 0:
        return f"Ya no te queda plata{f' hasta el {payday_name(p)}' if p.payday else ''}{cause}."
    limit = f"Para llegar, gasta hasta *{usd(int(p.free / p.days))} al día*."
    if not p.payday:
        return f"Si no te entra más, la plata te alcanza hasta el *{p.runs_out.day} de {month_name(p.runs_out)}*{cause}.\n{limit}"
    return f"La plata se te acaba el *{p.runs_out.day}*, {early(p)}{cause}.\n{limit}"


def arrival(p: Picture) -> str:
    if p.leftover is None or p.hides_forecast:
        return ""
    if p.leftover < 0:
        return _short(p)
    if not p.payday:
        return f"Si no te entra más, terminas {month_name(p.until - DAY)} con *{some(p.leftover)}*."
    if p.balance is None:
        return f"De este {p.payday.name} te sobrarán *{some(p.leftover)}*."
    return f"Llegas al {payday_name(p)} con *{some(p.leftover)}*."


def _introduce(conn: sqlite3.Connection, chat: str, data: dict, now: datetime) -> tuple | None:
    p = picture(conn, chat, data, now)
    unread = conn.execute("SELECT COUNT(*) n FROM finance_mails WHERE chat = ? AND result = 'unread'",
                          (chat,)).fetchone()["n"]
    read = sum(not m.told for m in p.moves) + len(p.held)
    if not read:
        if unread and not data.get("told_unread"):
            data["told_unread"] = True
            return UNREADABLE.format(count=count(unread, "aviso", "avisos")), "Ver formato", "settings"
        if not unread and not data.get("told_empty"):
            data["told_empty"] = True
            return (NO_MAIL,)
        return None
    data["introduced"] = iso(now)
    data["week"] = _week_key(p.now) if p.now.weekday() == 6 else data.get("week")
    data["month"] = _month_key(p.now)
    lines = [f"Leí {count(read, 'movimiento', 'movimientos')} en los avisos de tu banco.", arrival(p), month_line(p)]
    seen = noticed(p)
    if seen:
        lines.append(seen[0]["text"])
    if unread:
        lines.append(f"No entendí {count(unread, 'aviso', 'avisos')}: ese gasto falta en la cuenta.")
    lines.append(_to_confirm(p))
    lines.append("Te escribo con cada movimiento, y los domingos te resumo la semana.")
    if p.leftover is not None and p.leftover < 0:
        data["short"] = iso(p.until)
    return "\n".join(filter(None, lines)), "Ver mis gastos", "summary"


def _to_confirm(p: Picture) -> str:
    return f"Hay {count(len(p.held), 'movimiento', 'movimientos')} por confirmar en tu página: todavía no " \
           f"{'lo' if len(p.held) == 1 else 'los'} cuento." if p.held else ""


def _hold(data: dict, m: Move) -> tuple:
    data["asking"] = {"about": "spend" if m.doubt == money.NO_NAME else "hold", "key": m.id}
    if m.doubt == money.NO_NAME:
        options, text = [*ASKED, NO_DELETE_IT], f"{_told(m)} No lo cuento hasta que me digas. ¿En qué fue?"
    elif m.doubt == money.NO_AMOUNT:
        options = [usd(m.amount), usd(m.other), NO_DELETE_IT]
        text = f"{m.name}: el monto del aviso puede ser {usd(m.amount)} o {usd(m.other)}. No lo cuento hasta que me digas. ¿Cuánto fue?"
    else:
        options = [YES_COUNT_IT, NO_DELETE_IT]
        text = f"{_told(m)} Es mucho más de lo que sueles pagar, así que no lo cuento hasta que me digas. ¿Lo pagaste tú?"
    data.setdefault("holds", {})[m.id] = options
    return text.replace("*", ""), "", f"{HOLD}{m.id}"


def _told(m: Move) -> str:
    amount, nameless = f"*{usd(m.amount)}*", m.label in (*money.UNNAMED, "Reverso")
    came = "llegó" if m.amount == 1 else "llegaron"
    if m.kind == "in":
        if m.salary:
            return f"Cayó tu sueldo: {amount}."
        if m.through:
            return f"Te {came} {amount} de {m.name}, para {m.through}."
        who = f"Entró un depósito de {amount}." if nameless else f"Te {came} {amount} de {m.name}."
        return who if m.through is None else f"{who} No lo cuento como tuyo."
    if m.kind == "spend" and m.through == "":
        return f"Le pasaste {amount} a {m.name}. No lo cuento como gasto tuyo."
    if m.kind == "refund":
        return f"Te devolvieron {amount}{'' if nameless else f' de {m.name}'}."
    if m.kind == "own":
        return {"in": f"Te {came} {amount} desde otra cuenta tuya.",
                "out": f"Pasaste {amount} a otra cuenta tuya."}.get(m.via, f"Pasaste {amount} entre tus cuentas.")
    if m.kind != "spend":
        return {"cash": f"Retiraste {amount}.", "saving": f"Guardaste {amount} en tu ahorro.",
                "card": f"Pagaste {amount} de tu tarjeta."}[m.kind]
    if m.via == "transfer":
        return f"Le pasaste {amount} a {m.name}." if m.key == m.label else \
            f"Hiciste una transferencia de {amount}{'' if nameless else f' a {m.name}'}."
    if nameless:
        return f"{m.label} de {amount}: el aviso no dice en qué."
    return f"Pagaste {amount} {'de' if m.via == 'service' else 'en'} {m.name}{' con tu tarjeta de crédito' if m.via == 'credit' else ''}."


def _left(p: Picture, data: dict, moves: list[Move]) -> str:
    if p.balance is None:
        return ""
    if p.balance < 0:
        if data.get("mismatched"):
            return ""
        return _mismatch(p, data)
    data["mismatched"] = False
    changes = [m.effect for m in moves if m.effect]
    lead = "Ahora tienes" if any(c > 0 for c in changes) else "Te queda" if changes and p.balance == 1 else \
        "Te quedan" if changes else "Sigues con"
    return f"{'Sigues con' if not sum(changes) else lead} *{usd(p.balance)}* en el banco."


def _mismatch(p: Picture, data: dict) -> str:
    data["mismatched"], suspect = True, p.suspect()
    data["asking"] = {"about": "balance", "key": suspect.id if suspect else ""}
    if not suspect:
        return "Tu saldo ya no me cuadra: ¿cuánto tienes ahora en el banco?"
    return (f"Tu saldo ya no me cuadra. Lo más grande que salió fue *{usd(suspect.amount)}* de {suspect.name}, el {short_date(suspect.at)}.\n"
            "Si está mal, dime «bórralo». Si está bien, ¿cuánto tienes ahora en el banco?")


def _between_his_own(moves: list[Move]) -> list[Move]:
    ins, joined = [m for m in moves if (m.kind, m.via) == ("own", "in")], []
    for m in moves:
        other = next((i for i in ins if i.amount == m.amount), None) if (m.kind, m.via) == ("own", "out") else None
        if other:
            ins.remove(other)
            joined.append((m, other))
    gone = {other.id for _, other in joined}
    both = {m.id for m, _ in joined}
    return [replace(m, via="") if m.id in both else m for m in moves if m.id not in gone]


def _tell(conn: sqlite3.Connection, chat: str, data: dict, now: datetime) -> list[tuple]:
    p, news = picture(conn, chat, data, now), {*data["news"]}
    moves = [m for m in p.moves if {m.id, *m.repeats} <= news]
    held = [m for m in p.held if {m.id, *m.repeats} <= news]
    if time.monotonic() >= _sort_after and {m.label for m in moves} & {*_new_shops(conn, chat, data)}:
        return []
    data["news"] = [r["id"] for r in conn.execute("SELECT id FROM finance_moves WHERE chat = ? AND at > ?",
                                                  (chat, iso(now + timedelta(minutes=1)))) if r["id"] in news]
    lines, unclear, alerts, button, offers = [], defaultdict(list), [], (), []
    already_told = {notice.id for notice in p.noticed_too.values()}
    for m in _between_his_own(moves):
        twin, before = p.charged_twice(m), p.raised(m)
        told, idea = _told(m) + (f" Subió: antes eran {usd(before)} al mes." if before else ""), None
        if m.id in already_told:
            told += " Es lo que me contaste."
        if twin:
            apart = max(1, round((m.at - twin.at).total_seconds() / 60))
            idea = ideas.claim(m, twin, f"{m.label} te cobró 2 veces {usd(m.amount)}, con {count(apart, 'minuto', 'minutos')} "
                                        "de diferencia.")
        elif p.unclear(m):
            unclear[m.key].append(m)
            continue
        elif before:
            idea = ideas.pricier(p, m, before, told)
        elif m.settles:
            told = f"{told[:-1]}, su parte de {m.settles.buy.label}."
            idea = ideas.owed(p, m.settles, told)
        elif m.kind == "in":
            idea = ideas.windfall(p, data, m, told)
        if ideas.is_open(data, idea):
            offers.append(idea)
        else:
            lines.append(told)
    follow = ideas.follow(p, data, moves)
    if p.payday and any(m.kind == "in" and m.at == p.payday.last for m in moves):
        if ideas.is_open(data, saving := ideas.goal(p, data)):
            offers.append(saving)
        else:
            alerts.append(arrival(p).replace(f"al {payday_name(p)}", f"al próximo, el {p.until.day},"))
            if not p.hides_forecast and p.leftover is not None and p.leftover < 0:
                data["short"] = iso(p.until)
    spends = [m for m in moves if p.is_spend(m)]
    knows = p.balance is None or p.balance >= 0
    if spends and knows and not p.hides_forecast and p.leftover is not None and p.leftover < 0 and data.get("short") != iso(p.until):
        data["short"] = iso(p.until)
        most = max(spends, key=p.cost)
        cause = f", por los {usd(most.amount)} {f'de {most.name}' if most.label not in money.UNNAMED else 'del último pago'}"
        if ideas.is_open(data, plan := ideas.cut(p, data, _short(p, cause).split("\n")[0])):
            offers.append(plan)
        else:
            alerts.append(_short(p, cause))
            button = ("Abrir mis cuentas", "summary")
    left = _left(p, data, moves) if moves else ""
    questions = []
    for key, each in unclear.items():
        told = _told(replace(each[-1], amount=round(sum(m.amount for m in each), 2)))
        questions.append((told if len(each) == 1 else f"{told[:-1]}, en {len(each)} pagos.", "¿En qué fue?", f"{ASK}{key}"))
        data["asking"] = {"about": "spend", "key": key}
        data["asked"] = [*data.get("asked", []), *({each[0].label} - {*data.get("asked", [])})]
    notices = [n for n, idea in enumerate(offers) if idea.told and idea.key.split(":")[0] != "cut"]
    in_text = not questions and not notices
    if questions or offers:
        alerts = [*follow, *alerts]
    said = [("\n".join(filter(None, [*lines, left if in_text else "", *([] if questions or offers else follow)])),)]
    said += [(" ".join(filter(None, [told, left if n == len(questions) and not notices else "", question])).replace("*", ""), "", tab)
             for n, (told, question, tab) in enumerate(questions, 1)]
    said += [_offer(data, idea, left if notices and n == notices[-1] else "") for n, idea in enumerate(offers)]
    alerts = "\n\n".join(filter(None, alerts))
    if alerts and len(said) == 1:
        said = [("\n\n".join(filter(None, [said[0][0], alerts])), *button)]
    elif alerts:
        said.append((alerts, *button))
    said += [_hold(data, m) for m in held]
    data["look"] = True
    return [each for each in said if each[0]]


def _offer(data: dict, idea: ideas.Idea, left: str = "") -> tuple:
    data.setdefault("ideas", {})[idea.key] = {"options": idea.options}
    data["asking"] = {"about": "idea", "key": idea.key}
    return " ".join(filter(None, [idea.told, left, idea.question])).replace("*", ""), "", f"{IDEA}{idea.key}"


def _best_offer(conn: sqlite3.Connection, chat: str, data: dict, now: datetime, repeat: bool = False) -> list[tuple]:
    idea = ideas.best(picture(conn, chat, data, now), data, repeat)
    if not idea:
        return []
    data["proposed"] = f"{now.astimezone(settings.tz()):%Y-%m-%d}"
    return [_offer(data, idea)]


def _split_text(split: money.Split) -> str:
    names = listed([m.given for m in split.paid])
    text = f"{names} te {'pagó' if len(split.paid) == 1 else 'pagaron'} su parte de {split.buy.label}."
    if split.missing > 0:
        text += f" Te falta cobrar {usd(split.share)} a {'1 persona' if split.missing == 1 else f'cada una de {split.missing} personas'}."
    return text


def _week_key(at: datetime) -> str:
    return "-".join(map(str, at.isocalendar()[:2]))


def _month_key(at: datetime) -> str:
    return f"{at:%Y-%m}"


def monthly(p: Picture) -> str:
    month = p.month()
    lines = [month_line(p)]
    top = next(iter(p.by_category(month.start, month.end)), None)
    if top:
        lines.append(f"Donde más gastaste fue {WHERE[top[0]]}: *{usd(round(top[1]))}*.")
    if month.received:
        rest = round(month.received - month.spent)
        lines.append(f"Te entraron {usd(round(month.received))}: " + (
            "lo mismo que gastaste." if not rest else f"{usd(abs(rest))} {'más' if rest > 0 else 'menos'} de lo que gastaste."))
    return "\n".join(lines)


def _question(p: Picture, data: dict) -> tuple | None:
    asked = data.setdefault("asked", [])
    group_ = next((g for g in p.unsorted(p.now - 30 * DAY) if g[0].label not in asked), None)
    if not group_:
        return None
    first = group_[0]
    asked.append(first.label)
    total = f"En 30 días van {usd(round(sum(p.cost(m) for m in group_), 2))}."
    about = f"¿Para qué es lo que le pasas a {first.name}?" if first.via == "transfer" else f"¿Qué compras en {first.name}?"
    return f"{about} {total}", "", f"{ASK}{first.label}"


def vote(chat: str, poll: str, option: str, voters: list[str], now: datetime) -> None:
    with _changing() as conn:
        data = _data(conn, chat)
        key = (data or {}).get("polls", {}).get(poll)
        if not key or not set(aliases(voters)) & set(aliases(data["owner"])):
            return
        if key.startswith(IDEA):
            texts = _choose(picture(conn, chat, data, now), data, key[len(IDEA):], option)
            _save(conn, chat, data)
        elif key.startswith(HOLD):
            texts = _settle(conn, chat, data, key[len(HOLD):], option, now)
            _save(conn, chat, data)
    if key.startswith((IDEA, HOLD)):
        for text in texts:
            note(chat, text, now)
        return
    if option not in ASKED:
        return
    with _changing() as conn:
        data = _data(conn, chat)
        if data is None:
            return
        last = _asked_about(picture(conn, chat, data, now), key)
        if last is None:
            return
        done = _sort(data, last, None if option == SOMETHING_ELSE else option)
        _save(conn, chat, data)
        left = len(picture(conn, chat, data, now).unsorted(now - 30 * DAY))
    if left:
        note(chat, f"{done} Me {'falta' if left == 1 else 'faltan'} {left} por ordenar.", now, "Ordenar el resto", "unsorted")
    else:
        note(chat, done, now)


def _settle(conn: sqlite3.Connection, chat: str, data: dict, move_id: str, option: str, now: datetime) -> list[str]:
    m = _move_of(picture(conn, chat, data, now), move_id)
    if m is None or option not in data.get("holds", {}).get(move_id, []):
        return []
    if option == NO_DELETE_IT:
        done = _dismiss(picture(conn, chat, data, now), data, m)
    elif option in ASKED:
        data["fixes"].get("dismissed", {}).pop(m.id, None)
        done = _sort(data, m, None if option == SOMETHING_ELSE else option)
    else:
        done = _confirm(data, m, float(option[1:].replace(",", "")) if option.startswith("$") else None)
    data["mismatched"] = False
    return ["\n".join(filter(None, [done, _left(picture(conn, chat, data, now), data, [m])]))]


def _move_of(p: Picture, move_id: str) -> Move | None:
    return next((m for m in [*p.held, *p.moves, *p.dismissed] if move_id in (m.id, *m.repeats)), None)


def _confirm(data: dict, m: Move, amount: float | None = None) -> str:
    fixes = data["fixes"]
    fixes.get("dismissed", {}).pop(m.id, None)
    fixes["confirmed"] = [*{*fixes.get("confirmed", []), m.id}]
    if amount is not None:
        fixes.setdefault("amounts", {})[m.id] = m.amount = round(float(amount), 2)
    _answered(data, m)
    return f"Listo, ya cuento {m.name}, *{usd(m.amount)}*."


def _dismiss(p: Picture, data: dict, m: Move) -> str:
    told = [spend for spend, notice in p.noticed_too.items() if notice.id == m.id]
    data["fixes"].setdefault("dismissed", {})[m.id] = [m.id, *m.repeats, *told]
    _answered(data, m)
    return f"Listo, borré {m.name}, *{usd(m.amount)}* del {short_date(m.at)}. Ya no cuenta."


def _restore(data: dict, m: Move) -> str:
    dismissed = data["fixes"].get("dismissed", {})
    for key in [key for key, group_ in dismissed.items() if {m.id, *m.repeats} & {*group_}]:
        del dismissed[key]
    return f"Listo, {m.name}, *{usd(m.amount)}* del {short_date(m.at)}, está de vuelta."


def _answered(data: dict, m: Move) -> None:
    if (data.get("asking") or {}).get("key") in (m.id, *m.repeats):
        data["asking"] = None
    data["look"] = True


def _choose(p: Picture, data: dict, key: str, option: str) -> list[str]:
    do, texts = ideas.choose(p, data, key, option)
    if do:
        for _, other in data["ideas"][key]["options"]:
            for name, what in (("ignored", other.get("ignore")), ("not_mine", other.get("not_mine"))):
                data["fixes"][name] = [each for each in data["fixes"].get(name, []) if each != what]
    if "ignore" in do:
        ignore(data, do["ignore"])
    if "not_mine" in do:
        set_mine(data, do["not_mine"], False)
    data["look"] = True
    return texts


def _asked_about(p: Picture, key: str) -> Move | None:
    return next((m for m in reversed([*p.moves, *p.held]) if m.kind == "spend" and key in (m.label, m.id, *m.repeats)), None)


def _sort(data: dict, m: Move, category: str | None) -> str:
    kept = "Transferencias" if m.via == "transfer" else "Otros"
    set_category(data, m.key, category or kept)
    if (data.get("asking") or {}).get("key") in (m.label, m.id, *m.repeats):
        data["asking"] = None
    what = f"lo de {m.name}" if m.key == m.label else f"ese pago de {usd(m.amount)}"
    return f"Listo, {what} {f'va en {category}' if category else f'se queda en {kept}'}."


def weekly(p: Picture) -> str:
    monday = week_start(p.now)
    total, usual = p.spent(monday, p.now + DAY), p.usual_week()
    compared = ""
    if usual:
        extra = total - usual[0]
        jumps = [(amount - usual[1].get(c, 0), c) for c, amount in p.by_category(monday, p.now + DAY) if c != money.CASH]
        if abs(extra) < usual[0] * 0.08:
            compared = ", lo de siempre"
        elif extra < 0:
            compared = f", {usd(round(-extra))} menos de lo normal"
        else:
            compared = f", {usd(round(extra))} más de lo normal"
            if jumps and max(jumps)[0] > extra / 2:
                compared += f", sobre todo {WHERE[max(jumps)[1]]}"
    lines = [f"Gastaste *{usd(round(total))}* esta semana{compared}."]
    lines += [_split_text(s) for s in p.splits if any(m.at >= monday for m in s.paid)]
    return "\n".join(filter(None, [*lines, arrival(p) or month_line(p), _to_confirm(p)]))


def tick(now: datetime) -> None:
    with connect() as conn:
        chats = [(r["chat"], json.loads(r["data"])) for r in conn.execute("SELECT chat, data FROM finance")]
    for chat, data in chats:
        for said in _due(chat, data, now):
            note(chat, said[0], now, *said[1:])


def _due(chat: str, data: dict, now: datetime) -> list[tuple]:
    if not data.get("synced"):
        return []
    local, said = now.astimezone(settings.tz()), []
    with _changing() as conn:
        data = _data(conn, chat)
        if data is None:
            return []
        before, weekend = json.dumps(data), False
        last = parse((conn.execute("SELECT MAX(at) a FROM finance_moves WHERE chat = ? AND via NOT LIKE 'told%'",
                                   (chat,)).fetchone() or {})["a"])
        if now - (parse(data.get("mail_at")) or now) > SILENT_AFTER:
            if not data.get("silent"):
                data["silent"], said = True, [(SILENT, "Conectar correos", "connect")]
        elif last and now - last > QUIET_AFTER and data.get("introduced"):
            if not data.get("quiet"):
                data["quiet"], said = True, [(QUIET.format(days=(now - last).days),)]
        elif data.get("introduced") and local.day <= 3 and local.hour >= 9 and data.get("month") != _month_key(local):
            data["month"] = _month_key(local)
            p = picture(conn, chat, data, now)
            said = [(monthly(p), "Ver mis gastos", "summary")] if p.month().spent else []
        elif data.get("introduced") and local.weekday() == 6 and local.hour >= 19 and data.get("week") != _week_key(local):
            data["week"], weekend = _week_key(local), True
            p = picture(conn, chat, data, now)
            going = ideas.progress(p, data)
            text = "\n\n".join([weekly(p), *(["\n".join(["Así va lo que acordamos:", *going])] if going else [])])
            said = [each for each in ((text, "Abrir mis cuentas", "summary"), _question(p, data)) if each]
            if p.leftover is not None and p.leftover < 0 and not p.hides_forecast:
                data["short"] = iso(p.until)
        if data.get("introduced") and data.get("news"):
            said = [*_tell(conn, chat, data, now), *said]
        if data.get("introduced") and not data.get("asked_balance"):
            data["asked_balance"] = True
            if picture(conn, chat, data, now).balance is None:
                data["asking"] = {"about": "balance"}
                said.append((ASK_BALANCE,))
        if data.get("introduced") and not data.get("silent") and not data.get("quiet"):
            if ideas.waiting(data, now):
                texts, again = ideas.check(picture(conn, chat, data, now), data, now)
                said += [*((text,) for text in texts), *(_offer(data, idea) for idea in again)]
            asking, today = (data.get("asking") or {}).get("about") in ("balance", "idea", "hold"), f"{local:%Y-%m-%d}"
            new = data.get("look") or data.get("looked") != today
            if data.get("proposed") != today and (weekend or not said and not asking and local.hour >= 9 and new):
                data["look"], data["looked"] = False, today
                said += _best_offer(conn, chat, data, now)
        if json.dumps(data) != before:
            _save(conn, chat, data)
    return said


def deliver(now: datetime) -> bool:
    with connect() as conn:
        rows = conn.execute("SELECT n.*, f.data FROM finance_notes n JOIN finance f ON f.chat = n.chat "
                            "ORDER BY n.id").fetchall()
    for row in rows:
        chat, data = row["chat"], json.loads(row["data"])
        if now - (parse(row["at"]) or now) > NOTE_TTL:
            _drop(row["id"])
            continue
        others = strangers(chat, data["owner"])
        if others is None:
            return False
        if others:
            _drop(row["id"])
            if not data.get("crowd"):
                _mark(chat, "crowd", True)
                bridge.send(chat, CROWD)
                note_sent(chat, CROWD)
            continue
        if data.get("crowd"):
            _mark(chat, "crowd", False)
        try:
            if row["tab"].startswith(ASK):
                poll = bridge.poll(chat, row["text"], ASKED)
                _remember_poll(chat, poll, row["tab"][len(ASK):])
            elif row["tab"].startswith(HOLD):
                _remember_poll(chat, bridge.poll(chat, row["text"], data.get("holds", {}).get(row["tab"][len(HOLD):], [])), row["tab"])
            elif row["tab"].startswith(IDEA):
                options = data.get("ideas", {}).get(row["tab"][len(IDEA):], {}).get("options", [])
                _remember_poll(chat, bridge.poll(chat, row["text"], [label for label, _ in options]), row["tab"])
            elif row["button"]:
                bridge.page(chat, row["text"], row["button"], link(chat, row["tab"], now))
            else:
                bridge.send(chat, row["text"])
        except bridge.BridgeError as exc:
            log.warning("aviso de finanzas en espera (%s)", exc)
            return False
        _drop(row["id"])
        note_sent(chat, row["text"], now)
    return True


def _drop(note_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM finance_notes WHERE id = ?", (note_id,))


def _mark(chat: str, name: str, value) -> None:
    with _changing() as conn:
        data = _data(conn, chat)
        if data is not None:
            data[name] = value
            _save(conn, chat, data)


def _remember_poll(chat: str, poll: str, label: str) -> None:
    with _changing() as conn:
        data = _data(conn, chat)
        if data is not None:
            data.setdefault("polls", {})[poll] = label
            _save(conn, chat, data)


def link(chat: str, tab: str, now: datetime) -> str:
    kind = "connect" if tab == "connect" else "page"
    with connect() as conn:
        ticket = _new_key(conn, chat, kind, now, TICKET_TTL, tab)
    return f"{settings.public_url()}/g/finance.html#{kind}={ticket}"


def set_category(data: dict, label: str, category: str) -> None:
    if category not in CATEGORIES:
        raise GroupError(f"la categoría es una de: {', '.join(CATEGORIES)}.")
    data["fixes"]["categories"][label] = category


def ignore(data: dict, key: str) -> None:
    if not re.match(r"(?:fixed|split|payday|paid):.", key):
        raise GroupError("no sé qué corregir.")
    if key not in data["fixes"]["ignored"]:
        data["fixes"]["ignored"].append(key)


def state_balance(data: dict, amount, cash, now: datetime) -> None:
    told = {"stated": amount, "cash": cash}
    if amount is None and cash is None or any(value is not None and (type(value) not in (int, float) or not 0 <= value < 1e9)
                                              for value in told.values()):
        raise GroupError("dime cuánto tienes en el banco o en efectivo, en dólares.")
    data.update({name: {"at": iso(now), "amount": round(float(value), 2)} for name, value in told.items() if value is not None})
    data["look"] = True
    if amount is not None:
        data["mismatched"] = False
    if amount is not None and (data.get("asking") or {}).get("about") == "balance":
        data["asking"] = None


def set_mine(data: dict, label: str, mine: bool) -> None:
    fixes, key = data["fixes"], f"not_mine:{label}"
    fixes["not_mine"] = [each for each in fixes.get("not_mine", []) if each != label] + ([] if mine else [label])
    fixes["ignored"] = [each for each in fixes["ignored"] if each != key] + ([key] if mine else [])


def set_rule(data: dict, m: Move, low: float, high: float, what: dict) -> None:
    same = ("label", "kind", "min", "max")
    rule = {"label": m.label, "kind": m.kind, "min": low, "max": high, **what}
    kept = [each for each in data["fixes"].get("rules", []) if any(each[name] != rule[name] for name in same)
            or ("category" in each) != ("category" in rule)]
    data["fixes"]["rules"] = [*kept, rule]


def _range(args: dict) -> tuple[float, float] | None:
    told = {name: args.get(name) for name in ("amount", "min", "max") if args.get(name) is not None}
    if not told:
        return None
    if any(type(value) not in (int, float) or not 0 <= value < 1e9 for value in told.values()):
        raise GroupError("«amount», «min» y «max» son montos en dólares.")
    if "amount" in told:
        return told["amount"], told["amount"]
    low, high = told.get("min", 0), told.get("max", 1e9)
    if low > high:
        raise GroupError("«min» no puede ser mayor que «max».")
    return low, high


def _for_amounts(low: float, high: float) -> str:
    if low == high:
        return f"de {usd(low)}"
    return f"desde {usd(low)}" if high == 1e9 else f"hasta {usd(high)}" if not low else f"entre {usd(low)} y {usd(high)}"


def rule_text(p: Picture, rule: dict) -> str:
    does = f"va en {rule['category']}" if "category" in rule else "cuenta como tuyo" if rule["mine"] else "no cuenta como tuyo"
    way = "te manda" if rule["kind"] == "in" else "le pasas a"
    name = next((m.name for m in reversed(p.moves) if m.label == rule["label"]), rule["label"])
    who = f"{name} {way}" if rule["kind"] == "in" else f"{way} {name}"
    return f"Lo que {who} {_for_amounts(rule['min'], rule['max'])} {does}"


def set_payday(data: dict, date: datetime | None, days: list[int]) -> None:
    data["payday"] = {"date": f"{date:%Y-%m-%d}" if date else None, "days": days} if days else None
    data["look"] = True


def rename(data: dict, label: str, name: str) -> None:
    names, name = data["fixes"].setdefault("names", {}), " ".join(name.replace("*", " ").split())[:30]
    if name:
        names[label] = name
    else:
        names.pop(label, None)


def serve(name: str, body: dict, cookie: str, now: datetime) -> tuple[dict, str | None]:
    if name == "open":
        return _open(body, now)
    if name == "renew":
        return _renew(body, now)
    if name == "connect":
        return _connect(body, now)
    with _changing() as conn:
        row = _key(conn, cookie, "device")
        if not _live(row, now):
            raise Denied("Este enlace ya venció.")
        chat, data = row["chat"], _data(conn, row["chat"])
        if name == "category":
            before = data["fixes"]["categories"].get(str(body.get("label")))
            if body.get("category") is None:
                data["fixes"]["categories"].pop(str(body.get("label")), None)
            else:
                set_category(data, str(body.get("label"))[:60], str(body["category"]))
            _save(conn, chat, data)
            return {**page(conn, chat, data, now), "before": before}, None
        if name == "ignore":
            ignore(data, str(body.get("key") or "")[:120])
        elif name == "restore":
            data["fixes"]["ignored"] = [k for k in data["fixes"]["ignored"] if body.get("key") not in (None, k)]
        elif name == "balance":
            state_balance(data, body.get("amount"), body.get("cash"), now)
        elif name == "mine":
            set_mine(data, str(body.get("label") or "")[:60], body.get("mine") is True)
        elif name == "rename":
            rename(data, str(body.get("label") or "")[:60], str(body.get("name") or ""))
        elif name in ("confirm", "dismiss", "reinstate"):
            _change_move(picture(conn, chat, data, now), data, name, body)
        elif name == "forecast":
            data["hide_forecast"] = body.get("show") is not True
        elif name == "payday":
            set_payday(data, None, [])
            ideas.move_payday(picture(conn, chat, data, now), data)
        elif name == "unrule":
            data["fixes"]["rules"] = [rule for rule in data["fixes"].get("rules", []) if rule != body.get("rule")]
        elif name == "forget":
            conn.commit()
            stop(chat)
            bridge.send(chat, STOPPED)
            return {"gone": True}, None
        elif name != "page":
            raise Denied("Esta página no existe.")
        _save(conn, chat, data)
        return page(conn, chat, data, now), None


def _change_move(p: Picture, data: dict, name: str, body: dict) -> None:
    m, amount, category = _move_of(p, str(body.get("id") or "")), body.get("amount"), body.get("category")
    if m is None:
        raise GroupError("ese movimiento ya no está.")
    if name == "dismiss":
        _dismiss(p, data, m)
    elif name == "reinstate":
        _restore(data, m)
    else:
        if amount is not None and amount not in (m.amount, m.other):
            raise GroupError("ese monto no es uno de los del aviso.")
        if category is not None:
            set_category(data, m.id, str(category))
        _confirm(data, m, amount)


def _open(body: dict, now: datetime) -> tuple[dict, str]:
    with connect() as conn:
        row = _key(conn, body.get("ticket"), "page")
        if row["used"] or not _live(row, now):
            raise Denied("Este enlace ya se usó o venció.")
        conn.execute("UPDATE finance_keys SET used = ? WHERE hash = ?", (iso(now), row["hash"]))
        device = _new_key(conn, row["chat"], "device", now, DEVICE_TTL)
        return {**page(conn, row["chat"], _data(conn, row["chat"]), now), "tab": row["tab"]}, device


def _renew(body: dict, now: datetime) -> tuple[dict, None]:
    kind = "connect" if body.get("kind") == "connect" else "page"
    with connect() as conn:
        row = _key(conn, body.get("ticket"), kind)
        waiting = conn.execute("SELECT 1 FROM finance_notes WHERE chat = ? AND text = ?", (row["chat"], NEW_LINK)).fetchone()
        recent = conn.execute("SELECT 1 FROM finance_keys WHERE chat = ? AND kind = ? AND used IS NULL AND expires > ?",
                              (row["chat"], kind, iso(now + TICKET_TTL - timedelta(minutes=1)))).fetchone()
    if not waiting and not recent:
        note(row["chat"], NEW_LINK if kind == "page" else HELLO.split("\n")[1], now,
             "Conectar correos" if kind == "connect" else "Abrir mis cuentas", "connect" if kind == "connect" else row["tab"])
    return {"ok": True}, None


def _connect(body: dict, now: datetime) -> tuple[dict, None]:
    with connect() as conn:
        row = _key(conn, body.get("ticket"), "connect")
        if not _live(row, now):
            raise Denied("Este enlace ya venció.")
        chat, data = row["chat"], _data(conn, row["chat"])
        read = conn.execute("SELECT COUNT(*) n, SUM(result = 'move') m FROM finance_mails WHERE chat = ?", (chat,)).fetchone()
        since = parse(row["expires"]) - TICKET_TTL
        arrived = (parse(data.get("mail_at")) or since - DAY) >= since
        out = {"arrived": arrived, "synced": arrived and bool(data.get("synced")), "read": read["n"], "moves": read["m"] or 0}
        if body.get("key"):
            out["key"] = _new_key(conn, chat, "mail", now, MAIL_KEY_TTL)
            out["url"] = f"{settings.public_url()}/g/api/finance/mail"
    return out, None


def page(conn: sqlite3.Connection, chat: str, data: dict, now: datetime) -> dict:
    p = picture(conn, chat, data, now)
    today, fixed_labels = midnight(p.now), p.fixed_labels
    since = p.moves[0].at if p.moves else p.now
    months = [start for start in (month_start(p.now, back) for back in (2, 1, 0)) if start >= month_start(since)]
    unread = conn.execute("SELECT MAX(at) at, shape FROM finance_mails WHERE chat = ? AND shape <> '' GROUP BY shape "
                          "ORDER BY 1 DESC LIMIT 5", (chat,)).fetchall()
    missed = conn.execute("SELECT COUNT(*) n FROM finance_mails WHERE chat = ? AND result = 'unread'", (chat,)).fetchone()["n"]

    def shown(m: Move) -> dict:
        return {"id": m.id, "at": iso(m.at), "label": m.label, "name": m.name, "through": m.through,
                "person": m.person, "amount": m.amount, "category": m.category,
                "in": m.kind in ("in", "refund"), "spend": p.is_spend(m), "canceled": m.canceled, "kind": m.kind,
                "share": m.split.share if m.split else None, "people": m.split.people if m.split else None,
                "settles": f"Su parte de {m.settles.buy.label}" if m.settles else None, "fixed": m.label in fixed_labels, "doubt": m.doubt, "other": m.other}

    month, first = p.month(), max(week_start(p.now) - 28 * DAY, week_start(since))
    days = [first + timedelta(days=n) for n in range((today - first).days + 1)]
    return {
        "now": iso(p.now), "zone": str(settings.tz()), "name": data.get("name"), "categories": CATEGORIES, "mail_at": data.get("mail_at"),
        "skipped": data.get("skipped", 0), "forecast": {"leftover": p.leftover, "until": iso(p.until), "runs_out": iso(p.runs_out) if p.runs_out else None,
                     "days": p.days, "free": p.free, "everyday": p.everyday, "one_offs": bool(p.one_offs), "from_balance": p.balance is not None,
                     "payday": p.payday.name if p.payday else None},
        "hides_forecast": p.hides_forecast, "held": [shown(m) for m in reversed(p.held)],
        "dismissed": [shown(m) for m in sorted(p.dismissed, key=lambda m: m.at, reverse=True)][:30],
        "rules": [{"rule": rule, "text": rule_text(p, rule)} for rule in data["fixes"].get("rules", [])],
        "month": {"at": iso(month.start), "before_at": iso(month.before), "spent": month.spent, "same_days": month.same_days,
                  "received": month.received, "closed": month.end <= p.now, "line": p.running(month.start, month.end),
                  "before": p.running(month.before, month.start) if month.same_days is not None else []},
        "noticed": noticed(p), "choices": ASKED[:-1], "unsorted": [
            {**shown(g[-1]), "total": round(sum(p.cost(m) for m in g), 2), "times": len(g)} for g in p.unsorted(p.now - 30 * DAY)],
        "balance": p.balance, "stated": bool(data.get("stated")), "passing": [
            {"label": each.sender.label, "name": each.sender.name, "to": each.receiver.name if each.receiver else None,
             "times": len(each.deposits), "amount": each.sender.amount} for each in p.passing], "wallet": p.wallet if p.spans else None,
        "bills": [{"label": b.label, "amount": b.amount, "at": iso(b.next)} for b in p.bills],
        "days": [{"at": iso(d), "bank": round(p.bank_spent(d, d + DAY) - pocket, 2), "cash": round(p.cash_spent(d, d + DAY) + pocket, 2)}
                 for d in days for pocket in [sum(p.cost(m) for m in p.spends(d, d + DAY) if m.pocket)]],
        "same_days": dict(p.by_category(month.before, month.cut)) if month.same_days is not None else {},
        "months": [{"at": iso(start), "categories": p.by_category(start, end)}
                   for start, end in zip(months, [*months[1:], p.now + DAY])],
        "moves": [shown(m) for n, m in enumerate(reversed(p.moves)) if n < 600 or m.at >= months[0]], "missed": missed,
        "cash": {"week": round(p.cash_per_day * 7), "spans": [
            {"at": iso(s.start), "amount": s.amount, "days": max(1, round((s.end - s.start) / DAY)), "open": s.open, "over": s.open and s.end < p.now}
            for s in reversed(p.spans[-5:])]},
        "fixed": [{"label": f.label, "amount": f.amount, "day": f.day, "times": f.times} for f in p.fixed],
        "splits": [{"id": s.buy.id, "label": s.buy.label, "amount": s.buy.amount, "people": s.people, "share": s.share,
                    "missing": s.missing, "closed": s.closed, "at": iso(s.buy.at), "paid": [
                        {"name": m.given, "amount": m.amount, "at": iso(m.at)} for m in s.paid]}
                   for s in sorted(p.splits, key=lambda s: s.buy.at, reverse=True)[:12]],
        "payday": {"name": p.payday.name, "label": p.payday.label, "amount": p.payday.amount, "days": p.payday.days,
                   "next": iso(p.payday.next), "stated": p.payday.stated} if p.payday else None,
        "ignored": data["fixes"]["ignored"], "unread": [{"at": r["at"], "shape": r["shape"]} for r in unread]}


def answer(chat: str, args: dict, ids: list[str], name: str, now: datetime, message: str = "") -> dict:
    action = str(args.get("action") or "status")
    with connect() as conn:
        data = _data(conn, chat)
    if action == "start":
        if data is None:
            start(chat, ids, name, now)
            return {"message": "Empezado: ya salió el botón para conectar sus correos. Responde exactamente [SILENT]."}
        action = "connect"
    if data is None:
        raise GroupError("aquí no llevas las finanzas de nadie. Se empieza con action start, en un grupo donde solo estén "
                         "esa persona y tú.")
    _check_alone(chat, data["owner"])
    if action == "stop":
        stop(chat)
        return {"respuesta": STOPPED}
    if action == "connect":
        ask_to_connect(chat, HELLO.split("\n")[1], now)
        return {"message": "Ya salió el botón para conectar los correos. Responde exactamente [SILENT]."}
    if action == "open":
        note(chat, "Aquí están tus cuentas.", now, "Abrir mis cuentas", "summary")
        return {"message": "Ya salió el botón con la página. Responde exactamente [SILENT]."}
    with _changing() as conn:
        data = _data(conn, chat)
        first_balance = action == "balance" and args.get("amount") is not None and not data.get("stated")
        if action == "balance" and not args.get("amount") is args.get("cash") is None:
            state_balance(data, args.get("amount"), args.get("cash"), now)
            _save(conn, chat, data)
        if action in ("note_spend", "undo_spend"):
            done = _note_spend(conn, chat, data, args, message, now) if action == "note_spend" else _undo_spend(conn, chat, args)
            _save(conn, chat, data)
            return {"respuesta": _in_markdown(done), "nota": SAY_IT}
        if action in PREFERENCES:
            done = _prefer(conn, chat, data, action, args, now)
            _save(conn, chat, data)
            return {"respuesta": _in_markdown(done), "nota": SAY_IT}
        p = picture(conn, chat, data, now)
        if action in ONE_MOVE:
            done, changed = _one_move(p, data, action, args)
            data["mismatched"] = False
            done = "\n".join(filter(None, [done, _left(picture(conn, chat, data, now), data, [changed])]))
            _save(conn, chat, data)
            return {"respuesta": _in_markdown(done), "nota": SAY_IT}
        if not p.moves and not p.held:
            raise GroupError("todavía no llega ningún aviso de su banco: sin eso no sabes nada de su plata.")
        if action in ("category", "not_fixed", "not_split", "paid", "not_mine", "mine", "rename", "forget_rule"):
            done = _correct(p, data, action, str(args.get("what") or ""),
                            str(args.get("name" if action == "rename" else "category") or ""), _range(args))
            _save(conn, chat, data)
            return {"respuesta": _in_markdown(done)}
        if action in PLANS:
            said = _plan(p, conn, chat, data, action, args, now)
            if action in AGREED:
                change = f"{action}:{plain(args.get('what'))}:{args.get('date') or ''}"
                told = said[0][0] if action == "plans" else ideas.together(data, message, change, said[0][0])
                _save(conn, chat, data)
                return {"respuesta": _in_markdown(told), "nota": SAY_IT_ONCE}
            _save(conn, chat, data)
        if action == "balance" and p.balance is not None and p.balance < 0:
            told = _mismatch(p, data)
            _save(conn, chat, data)
            return {"respuesta": _in_markdown(told), "nota": SAY_IT}
    if action in PLANS:
        for each in said:
            note(chat, each[0], now, *each[1:])
        return {"message": "Ya se lo escribí yo. Responde exactamente [SILENT]."}
    if action == "forecast":
        return {"respuesta": _in_markdown(breakdown(p)), "breakdown": figures(p), "nota": f"{SAY_IT} Las cuentas ya están hechas."}
    said = "\n".join([_reply(p, action, args), *([KEEPING_BALANCE] if first_balance else [])])
    return {"respuesta": _in_markdown(said), "nota": SAY_IT}


def _date(args: dict, now: datetime, furthest: int) -> datetime | None:
    if not args.get("date"):
        return None
    try:
        date = datetime.strptime(str(args["date"]), "%Y-%m-%d").replace(tzinfo=settings.tz())
    except ValueError:
        raise GroupError("«date» es una fecha YYYY-MM-DD.") from None
    today = midnight(now.astimezone(settings.tz()))
    if not today < date <= today + furthest * DAY:
        raise GroupError(f"«date» va de mañana a {furthest} días desde hoy.")
    return date


def _prefer(conn: sqlite3.Connection, chat: str, data: dict, action: str, args: dict, now: datetime) -> str:
    if action != "payday":
        data["hide_forecast"] = action == "hide_forecast"
        return "Listo, ya no te muestro el pronóstico. Cuando lo quieras de vuelta, dímelo." if data["hide_forecast"] else \
            "\n".join(filter(None, ["Listo, te muestro el pronóstico otra vez.", arrival(picture(conn, chat, data, now))]))
    date, days = _date(args, now, FURTHEST_PAYDAY), args.get("days") or []
    if not isinstance(days, list) or any(type(day) is not int or not 1 <= day <= 31 for day in days):
        raise GroupError("«days» es una lista de días del mes, de 1 a 31.")
    if not date and not days and not data.get("payday"):
        raise GroupError("falta «date», el próximo día de cobro, o «days», los días del mes en que cobra.")
    set_payday(data, date, sorted({*days}) or ([date.day] if date else []))
    p = picture(conn, chat, data, now)
    ideas.move_payday(p, data)
    done = f"Listo, tu próximo sueldo llega el {p.payday.next.day} de {month_name(p.payday.next)}." if data["payday"] else \
        "Listo, vuelvo a calcular tu día de cobro con tus depósitos."
    return "\n".join(filter(None, [done, arrival(p)]))


def _one_move(p: Picture, data: dict, action: str, args: dict) -> tuple[str, Move]:
    what, amount, asking = str(args.get("what") or ""), args.get("amount"), data.get("asking") or {}
    groups = {"delete_move": [*p.moves, *p.held], "restore_move": p.dismissed, "confirm_move": p.held}
    moves = sorted(groups[action], key=lambda m: m.at, reverse=True)
    fits = [m for m in moves if (not what or _called(what, m)) and (amount is None or action == "confirm_move" or amount in (m.amount, m.other))]
    if not what and amount is None or action == "confirm_move" and not what:
        fits = [m for m in moves if asking.get("key") in (m.id, *m.repeats)] or fits
    if not fits:
        raise GroupError({"delete_move": "no hay un movimiento así.", "restore_move": "no hay un movimiento borrado así.",
                          "confirm_move": "no hay un movimiento así por confirmar."}[action])
    m = fits[0]
    if action == "delete_move":
        return _dismiss(p, data, m), m
    if action == "restore_move":
        return _restore(data, m), m
    if amount is not None and (type(amount) not in (int, float) or not 0.01 <= amount < 1e9):
        raise GroupError("«amount» es cuánto fue, en dólares.")
    if m.doubt == money.NO_AMOUNT and amount is None:
        raise GroupError(f"falta «amount»: pregúntale si fueron {usd(m.amount)} o {usd(m.other)}.")
    return _confirm(data, m, amount), m


PARTS = {"balance": "En el banco", "not_his": "Plata que solo pasa por tu cuenta", "wallet": "En efectivo", "salary": "Tu último sueldo",
         "flow": "Lo que entró y salió desde entonces", "income": "Sueldos que llegan antes"}


def breakdown(p: Picture) -> str:
    ahead = p.ahead
    if ahead.leftover is None:
        return ASK_BALANCE if p.balance is None else "Con 2 semanas de movimientos te digo hasta cuándo te alcanza."
    until = f"al {payday_name(p)}" if p.payday else f"a fin de {month_name(p.until - DAY)}"
    parts = [f"• {PARTS[name]}: {usd(amount)}" for name, amount in ahead.parts.items() if amount]
    bills = [f"• {b.label}, el {short_date(b.next)}: {usd(-b.amount)}" for b in ahead.bills]
    daily = f"• Gastos de todos los días, {usd(ahead.everyday)} por {count(ahead.days, 'día', 'días')}: {usd(-round(ahead.everyday * ahead.days, 2))}"
    end = f"{'Te faltan' if ahead.leftover < 0 else 'Te quedan'} *{usd(abs(ahead.leftover))}*."
    return "\n".join([f"Así sale la cuenta hasta llegar {until}:", *parts, *bills, daily, end])


def figures(p: Picture) -> dict:
    ahead = p.ahead
    return {**ahead.parts, "until": f"{ahead.until:%Y-%m-%d}", "bills": [{"label": b.label, "amount": b.amount} for b in ahead.bills],
            "free": ahead.free, "everyday": ahead.everyday, "days": ahead.days,
            "everyday_total": round(ahead.everyday * ahead.days, 2), "leftover": ahead.leftover}


def _note_spend(conn: sqlite3.Connection, chat: str, data: dict, args: dict, message: str, now: datetime) -> str:
    amount, ago = args.get("amount"), args.get("days_ago") or 0
    if type(amount) not in (int, float) or not 0.01 <= amount < 1e6:
        raise GroupError("falta «amount»: cuánto gastó.")
    if type(ago) is not int or not 0 <= ago <= LONGEST_AGO:
        raise GroupError(f"«days_ago» va de 0 a {LONGEST_AGO}.")
    what = _without_article(args.get("what"))
    known = _known_shop(picture(conn, chat, data, now), what)
    label = known.label if known else bank.tidy(what) or money.NAMELESS_SPEND
    category = next((c for c in bank.CATEGORIES if plain(c) == plain(args.get("category"))), "")
    if known and known.category not in money.UNSORTED:
        category = known.category
    at = midnight(now.astimezone(settings.tz()) - (ago - 1) * DAY) - timedelta(minutes=1) if ago else now
    spend_id = f"told:{_hash('|'.join((message or iso(now), str(amount), plain(what), str(ago))))[:16]}"
    conn.execute("INSERT OR REPLACE INTO finance_moves VALUES (?, ?, ?, 'spend', ?, ?, ?, 0, 0, ?, NULL, '', 0)",
                 (chat, spend_id, iso(at), round(float(amount), 2), label, category or bank.category_of(what),
                  SPENT_WITH.get(args.get("paid"), money.TOLD)))
    p = picture(conn, chat, data, now)
    if notice := p.noticed_too.get(spend_id):
        return f"Ese ya me llegó de tu banco: {notice.name}, *{usd(notice.amount)}*. Cuenta una sola vez."
    noted = next(m for m in p.moves if m.id == spend_id)
    lines = [f"Anotado: {noted.name}, *{usd(noted.amount)}*{f' del {short_date(noted.at)}' if ago else ''}."]
    if noted.via == money.TOLD_BANK:
        lines.append(_left(p, data, [noted]))
    elif noted.via == money.TOLD:
        lines.append("Lo cuento como efectivo. Si fue con tarjeta y llega el aviso de tu banco, no lo sumo dos veces.")
    lines += ideas.follow(p, data, [noted])
    if p.unclear(noted):
        data["asking"] = {"about": "spend", "key": spend_id}
        lines.append("¿En qué fue?")
    return "\n".join(filter(None, lines))


def _without_article(what) -> str:
    return ARTICLE.sub("", " ".join(str(what or "").replace("*", " ").split()))


def _known_shop(p: Picture, what: str) -> Move | None:
    want = plain(what).split()
    found = {m.label: m for m in p.moves if want and m.kind == "spend" and not m.person and m.label not in money.UNNAMED
             and plain(m.label).split()[:len(want)] == want}
    return next(iter(found.values())) if len(found) == 1 else None


def _undo_spend(conn: sqlite3.Connection, chat: str, args: dict) -> str:
    want, amount = {*plain(_without_article(args.get("what"))).split()}, args.get("amount")
    rows = conn.execute("SELECT id, label, amount FROM finance_moves WHERE chat = ? AND via LIKE 'told%' ORDER BY rowid DESC",
                        (chat,)).fetchall()
    row = next((r for r in rows if want <= {*plain(r["label"]).split()} and amount in (None, r["amount"])), None)
    if row is None:
        raise GroupError("no hay un gasto así entre los que te contó. Para uno de su banco, action delete_move.")
    conn.execute("DELETE FROM finance_moves WHERE chat = ? AND id = ?", (chat, row["id"]))
    return f"Listo, borré {row['label']}, *{usd(row['amount'])}*."


def _plan(p: Picture, conn: sqlite3.Connection, chat: str, data: dict, action: str, args: dict, now: datetime) -> list[tuple]:
    what, amount = str(args.get("what") or ""), args.get("amount")
    if action == "ideas":
        return _best_offer(conn, chat, data, now, True) or [(ideas.NOTHING_NEW,)]
    if action == "plans":
        going = ideas.progress(p, data)
        return [("\n".join(["Así va lo que acordamos:", *going]) if going else "Todavía no acordamos nada. Pídeme una idea.",)]
    if action in ("accept", "dismiss"):
        key = (data.get("asking") or {}).get("key", "")
        options = data.get("ideas", {}).get(key, {}).get("options", [])
        if not options:
            raise GroupError("no hay una idea esperando respuesta.")
        fits = [label for label, do in options if ("plan" in do if action == "accept" else not {"plan", "ignore", "not_mine"} & do.keys())]
        if fits:
            return [(text,) for text in _choose(p, data, key, fits[0])]
        data["asking"], data["no"], data["look"] = None, [*data.get("no", []), key], True
        return [(ideas.NOT_AGAIN,)]
    if action == "quit":
        want = {*plain(what).split()}
        return [(ideas.quit_plan(data, lambda name: bool(want & {*plain(name).split()})),)]
    if action in ("goal", "limit") and (type(amount) not in (int, float) or amount <= 0):
        raise GroupError("falta «amount»: cuánto.")
    date = _date(args, now, FURTHEST_PLAN)
    until = date + DAY if date else None
    found = next((m for m in reversed(p.moves) if m.kind == "spend" and _called(what, m)), None)
    if action == "goal":
        plan, text = ideas.asked_goal(p, amount, until)
    elif action == "limit":
        category = next((c for c in bank.CATEGORIES if plain(what) and plain(what) in plain(c)), "")
        if not category and not found:
            raise GroupError(f"no hay gastos de «{what}».")
        plan, text = ideas.asked_limit(p, amount, category, "" if category else found.label, until)
    else:
        if not found:
            raise GroupError(f"no hay pagos de «{what}».")
        plan, text = ideas.asked_drop(p, found.label)
    if plan:
        ideas.keep(data, plan)
        data["asking"] = None
    return [(text,)]


def _in_markdown(text: str) -> str:
    return text.replace("*", "**")


def _correct(p: Picture, data: dict, action: str, what: str, value: str, amounts: tuple[float, float] | None = None) -> str:
    if action == "forget_rule":
        return _forget_rule(p, data, what, amounts)
    if action in ("not_split", "paid"):
        splits = [s for s in reversed(p.splits) if action == "not_split" or s.missing > 0]
        split = next((s for s in splits if _called(what, s.buy)), splits[0] if len(splits) == 1 and not what else None)
        if not split:
            raise GroupError(f"no hay una compra dividida que se llame «{what}»."
                             if what else "dime qué compra dividida es, en «what».")
        if action == "paid":
            ignore(data, f"paid:{split.buy.id}")
            return f"Listo, ya no te deben nada de {split.buy.label}."
        ignore(data, f"split:{split.buy.id}")
        return f"{split.buy.label} cuenta completo: {usd(split.buy.amount)}."
    asking = data.get("asking") or {}
    asked = asking.get("key") if action == "category" and not what and asking.get("about") == "spend" else None
    by_amount = amounts is not None and not asked and action in ("category", "not_mine", "mine")
    found = _asked_about(p, asked) if asked else next(
        (m for m in reversed(p.moves) if _called(what, m) and (
            m.kind in ("in", "spend") and amounts[0] - 0.005 < m.amount < amounts[1] + 0.005 if by_amount
            else m.kind == "in" or action not in ("not_mine", "mine"))), None)
    if not found:
        raise GroupError(f"no hay movimientos de «{what}».")
    label = found.label
    if action == "not_fixed":
        ignore(data, f"fixed:{label}")
        return f"{label} salió de pagos fijos."
    if by_amount:
        category = next((c for c in CATEGORIES if plain(c) == plain(value)), "")
        if action == "category" and not category:
            raise GroupError(f"la categoría es una de: {', '.join(CATEGORIES)}.")
        set_rule(data, found, *amounts, {"category": category} if action == "category" else {"mine": action == "mine"})
        return f"{rule_text(p, data['fixes']['rules'][-1])}. Lo demás sigue igual."
    if action in ("not_mine", "mine"):
        set_mine(data, label, action == "mine")
        return f"Listo, lo que te llega de {found.name} {'cuenta otra vez' if action == 'mine' else 'ya no cuenta'} como tuyo."
    if action == "rename":
        rename(data, label, value)
        return f"Listo, {found.name} ahora es {data['fixes']['names'].get(label, found.label)}."
    category = next((c for c in CATEGORIES if plain(c) == plain(value)), value)
    if asked:
        return _sort(data, found, category)
    set_category(data, found.key, category)
    return f"{found.name} pasó a {category}."


def _forget_rule(p: Picture, data: dict, what: str, amounts: tuple[float, float] | None) -> str:
    rules, want = data["fixes"].get("rules", []), {*plain(what).split()}
    names = {rule["label"]: next((m.name for m in p.moves if m.label == rule["label"]), "") for rule in rules}
    gone = [rule for rule in rules if want <= {*plain(f"{rule['label']} {names[rule['label']]}").split()}
            and amounts in (None, (rule["min"], rule["max"]))]
    if not want or not gone:
        raise GroupError("no hay una regla así.")
    data["fixes"]["rules"] = [rule for rule in rules if rule not in gone]
    return "\n".join(f"Borré esta regla: {rule_text(p, rule)}." for rule in gone)


def _called(what: str, m: Move) -> bool:
    want, words = [w for w in plain(what).split() if w not in ("mi", "mis", "la", "el", "de", "a")], plain(f"{m.name} {m.label}")
    return bool(want) and (" ".join(want) in words or set(want) <= set(words.split()))


def _reply(p: Picture, action: str, args: dict) -> str:
    if action == "afford":
        amount = args.get("amount")
        if type(amount) not in (int, float) or amount <= 0:
            raise GroupError("falta «amount»: cuánto cuesta.")
        if p.leftover is None:
            return "Todavía no sé cuánto tienes. Dime cuánta plata hay en tu banco y te digo si te alcanza."
        after = p.leftover - amount
        when = f"al {payday_name(p)}" if p.payday else f"a fin de {month_name(p.until - DAY)}"
        if after >= 0:
            return f"*Sí.* Llegas {when} con {some(after)}."
        return f"*Todavía no.* Te faltarían {usd(round(-after))}." + (f" Espera {when}." if p.payday else "")
    if action == "owed":
        open_splits = [s for s in p.splits if s.missing > 0]
        return "\n".join(_split_text(s) for s in open_splits[-4:]) or "Nadie te debe, según los avisos de tu banco."
    period, what = str(args.get("period") or "month"), str(args.get("what") or "")
    if action == "spent":
        return _spent(p, period, what)
    if action == "received":
        return _received(p, period, what)
    if action == "moves":
        return _latest(p, what)
    if action == "fixed":
        return _fixed(p)
    if action == "balance" and args.get("amount") is args.get("cash") is None:
        return f"Tienes *{usd(p.balance)}* en el banco, según tus avisos." if p.balance is not None else \
            "Todavía no sé cuánto tienes. Dime cuánta plata hay en tu banco y desde ahí llevo la cuenta."
    if action == "balance":
        told = [f"*{usd(p.balance)}* en el banco" if args.get("amount") is not None else "",
                f"*{usd(p.wallet)}* en efectivo" if args.get("cash") is not None else ""]
        return "\n".join(filter(None, [f"Listo, tienes {listed([each for each in told if each])}.", arrival(p)]))
    if action == "status":
        return "\n".join(filter(None, [arrival(p), month_line(p)]))
    raise GroupError("no conozco esa acción.")


def _span(p: Picture, period: str) -> tuple[datetime, datetime, str]:
    today = midnight(p.now)
    if period in MONTHS:
        back = (p.now.month - 1 - MONTHS.index(period)) % 12
        return month_start(p.now, back), month_start(p.now, back - 1) if back else p.now + DAY, f"en {period}"
    spans = {"today": (today, p.now + DAY, "hoy"), "yesterday": (today - DAY, today, "ayer"),
             "week": (week_start(p.now), p.now + DAY, "esta semana"),
             "last_week": (week_start(p.now) - 7 * DAY, week_start(p.now), "la semana pasada"),
             "month": (month_start(p.now), p.now + DAY, "este mes"),
             "last_month": (month_start(p.now, 1), month_start(p.now), "el mes pasado")}
    if period not in spans:
        raise GroupError(f"«period» es uno de: {', '.join([*spans, *MONTHS])}.")
    return spans[period]


def _received(p: Picture, period: str, what: str) -> str:
    start_at, end_at, when = _span(p, period)
    hits = [m for m in p.moves if m.kind == "in" and start_at <= m.at < end_at and (
        _called(what, m) and (not m.canceled or m.through is not None) if what else not m.canceled and not m.settles)]
    if not hits:
        return f"No veo {f'transferencias de {what}' if what else 'plata que te haya entrado'} {when}."
    names = {m.name for m in hits}
    who = f"{names.pop()} te mandó" if what and len(names) == 1 else "Te entraron"
    return f"{who} *{usd(sum(m.amount for m in hits))}* {when}, en {count(len(hits), 'depósito', 'depósitos')}." \
           + (" No la cuento como tuya." if all(m.through is not None for m in hits) else "")


def _latest(p: Picture, what: str) -> str:
    hits = [m for m in reversed(p.moves) if (not m.canceled or m.through is not None) and (not what or _called(what, m)
                                                                or plain(what) == plain(m.category))][:5]
    if not hits:
        return f"No veo movimientos de {what}."
    return "\n".join(f"• {short_date(m.at)}: {m.name}, {'+' if m.kind in ('in', 'refund') else ''}{usd(m.amount)}"
                     for m in hits)


def _fixed(p: Picture) -> str:
    if not p.fixed:
        return "No veo pagos fijos: aparecen desde el segundo mes seguido."
    month = sum(f.amount for f in p.fixed)
    return "\n".join([f"Pagas *{usd(round(month))}* al mes en pagos fijos, {usd(round(12 * month))} al año:",
                      *(f"• {f.label}, {usd(f.amount)}, cerca del {f.day}" for f in p.fixed)])


def _spent(p: Picture, period: str, what: str) -> str:
    start_at, end_at, when = _span(p, period)
    categories = p.by_category(start_at, end_at)
    if what:
        want = plain(what)
        category = next(((c, v) for c, v in categories if want in plain(c)), None)
        if category:
            return f"Gastaste *{usd(round(category[1]))}* {WHERE[category[0]]} {when}."
        hits = [m for m in p.spends(start_at, end_at) if _called(what, m)]
        if not hits:
            return f"No veo gastos de {what} {when}."
        total, name = usd(sum(p.cost(m) for m in hits)), hits[-1].name if len({m.label for m in hits}) == 1 else what
        if all(m.via == "transfer" for m in hits):
            return f"Le pasaste *{total}* a {name} {when}, en {count(len(hits), 'transferencia', 'transferencias')}."
        return f"Gastaste *{total}* en {name} {when}, en {count(len(hits), 'compra', 'compras')}."
    total = p.spent(start_at, end_at)
    if not categories:
        return f"No veo gastos {when}."
    top = "\n".join(f"• {c} {usd(round(v))}" for c, v in categories[:3])
    return f"Gastaste *{usd(round(total))}* {when}, sobre todo en:\n{top}"


PENDING = {"idea": "\n\nLe propusiste algo para su plata y no ha contestado: si dice que sí, action accept; si dice que no, "
                   "action dismiss; si cambia el monto, action goal, limit o drop.",
           "balance": "\n\nLe preguntaste cuánto tiene en el banco y no ha contestado: si escribe un número, es eso "
                      "(action balance, «amount»). Si dice que ese movimiento está mal o que lo borres, action delete_move, sin «what».",
           "hold": "\n\nLe preguntaste por un movimiento que todavía no cuentas y no ha contestado: si dice que sí es suyo o cuánto fue, action "
                   "confirm_move (con «amount» si te dijo cuánto); si dice que no, action delete_move; en los dos, sin «what».",
           "spend": "\n\nLe preguntaste en qué fue un gasto y no ha contestado: si te lo dice, usa action category con su "
                    "«category» y sin «what». Si dice que no es suyo o que lo borres, action delete_move, sin «what»."}


def _asking(chat: str) -> str:
    with connect() as conn:
        return ((_data(conn, chat) or {}).get("asking") or {}).get("about", "")


def context(chat: str, name: str, now: datetime) -> str:
    local = now.astimezone(settings.tz())
    return (f"Ahora: {WEEKDAYS[local.weekday()]} {local.day} de {MONTHS[local.month - 1]}, {local:%H:%M} de {local.year}.\n\n"
            f"Este es el grupo de finanzas de {name or 'esta persona'}: solo están esa persona y tú, y te habla sin "
            "mencionarte. Todo lo de su plata sale de la herramienta `finance`; nunca inventes ni calcules un número. "
            "Contesta con «respuesta» tal cual, sin agregar nada ni ser sarcástico. Las ideas para su plata las arma la "
            "herramienta con sus movimientos (action ideas): no inventes otras ni les pongas números. Si te cuenta un gasto, anótalo "
            "con action note_spend: nunca le digas que no hace falta. Si pregunta de dónde sale un número o si llega a una fecha, action "
            "forecast trae cada cifra ya sumada. Si pide un hilo de T3 Code, lánzalo con `agent_thread`; en "
            "«request» pon lo que quiere y lo que se dijo aquí que el hilo necesite, sin montos ni nombres que no hagan falta."
            + PENDING.get(_asking(chat), ""))


def guard(tool_name: str = "", **_) -> dict | None:
    from gateway.session_context import get_session_env
    chat = get_session_env("HERMES_SESSION_CHAT_ID", "")
    if tool_name in TOOLS_HERE or not chat.endswith("@g.us") or not on(chat):
        return None
    if tool_name == "agent_thread" and _asked_for_a_thread(chat, get_session_env("HERMES_SESSION_MESSAGE_ID", "")):
        return None
    return {"action": "block", "message": "En el grupo de finanzas solo usas `finance` y `group_remind`, y `agent_thread` cuando esa "
                                          "persona pide un hilo: nada más de aquí sale a otro lado."}


def _asked_for_a_thread(chat: str, message: str) -> bool:
    with connect() as conn:
        said = conn.execute("SELECT text FROM messages WHERE chat = ? AND source <> 'anton' AND (key = ? OR id > (SELECT "
                            "COALESCE(MAX(id), 0) FROM messages WHERE chat = ? AND source = 'anton'))",
                            (chat, message, chat)).fetchall()
    return any(ASKS_FOR_A_THREAD.search(plain(each["text"])) for each in said) or agent.answers_a_thread(chat, message)


def status(conn: sqlite3.Connection, chat: str) -> dict | None:
    data = _data(conn, chat)
    if data is None:
        return None
    results = dict(conn.execute("SELECT result, COUNT(*) FROM finance_mails WHERE chat = ? GROUP BY result", (chat,)).fetchall())
    p = picture(conn, chat, data, settings.now())
    spends = p.spends(p.now - 120 * DAY, p.now + DAY)
    older = conn.execute("SELECT COUNT(*) n FROM finance_mails WHERE chat = ? AND reader < ?", (chat, bank.READER)).fetchone()["n"]
    return {"mail_at": data.get("mail_at"), "synced": data.get("synced"), "mails": results, "older_reader": older,
            "set_aside": sum(len(each.deposits) for each in p.passing), "spends": len(spends), "held": len(p.held),
            "unsorted": sum(m.category in money.UNSORTED for m in spends), "learned": len(data.get("learned", {})),
            "offered": len(data.get("ideas", {})), "plans": [plan["kind"] for plan in data.get("plans", {}).values()],
            "dismissed": len(data.get("no", []))}


def add_to_group(chat: str, ids: list[str], now: datetime) -> str:
    greeting = group.added(chat, ids, now)
    if not fits(chat, ids):
        return greeting
    try:
        start(chat, ids, "", now)
    except GroupError as exc:
        log.warning("finanzas sin empezar en un grupo nuevo: %s", exc)
        return greeting
    return ""
