from __future__ import annotations

import logging
import re
import sqlite3
from datetime import datetime, timedelta

from . import bridge, group, settings
from .store import admins, aliases, connect, groups_of, human, iso, jid, load, name_of, parse, plain

log = logging.getLogger("anton")

CLOCK = "09:00"
TOO_LATE = timedelta(hours=6)


def _following(clock: str, now: datetime) -> datetime:
    hour, minute = map(int, clock.split(":"))
    local = now.astimezone(settings.tz())
    today = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return today if today > local else today + timedelta(days=1)


def _clock(value: str) -> str:
    found = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(value or CLOCK).strip())
    if not found:
        raise group.GroupError(f"«{value}» no es una hora HH:MM.")
    return f"{int(found[1]):02d}:{found[2]}"


def _person(conn: sqlite3.Connection, chat: str, ids: list[str], who: str, now: datetime) -> tuple[str, str, str]:
    chats, number = groups_of(conn, ids), re.sub(r"\D", "", who)
    if len(number) >= 8:
        shared = set(chats) & set(groups_of(conn, [number]))
        if not shared:
            for c in chats:
                admins(conn, c, now)
            shared = set(chats) & set(groups_of(conn, [number]))
        if not shared:
            raise group.GroupError("ese número no está en ningún grupo donde estemos tú y yo: agréguenlo a uno y "
                                   "pídemelo otra vez.")
        home = chat if chat in shared else min(shared)
        return number, name_of(conn, home, [number]) or " ".join(re.sub(r"[+()\d-]", " ", who).split()), home
    chats = [chat] if chat.endswith("@g.us") else chats
    want, hit = plain(who), {}
    for c in chats:
        for r in conn.execute("SELECT id, name FROM people WHERE chat = ? ORDER BY last_at DESC", (c,)):
            if want and want in plain(r["name"]):
                hit.setdefault((aliases([r["id"]]) or [r["id"]])[0], (r["id"], r["name"], c))
    if not hit:
        raise group.GroupError(f"no encuentro a «{who}» en un grupo donde estemos tú y yo. Si está y nunca ha escrito, "
                               "pásame su número.")
    if len(hit) > 1:
        raise group.GroupError(f"hay varios «{who}»: " + ", ".join(sorted({name for _, name, _ in hit.values()}))
                               + ". ¿Cuál?")
    return next(iter(hit.values()))


def add(chat: str, ids: list[str], by: str, who: str, text: str, clock: str, now: datetime) -> dict:
    text, clock = str(text or "").strip()[:1000], _clock(clock)
    if not text:
        raise group.GroupError("falta «text».")
    if not aliases(ids):
        raise group.GroupError("no sé quién me lo pide.")
    first = _following(clock, now)
    with connect() as conn:
        person, name, home = _person(conn, chat, ids, str(who or ""), now)
        by = f"{by or 'alguien'}, de «{load(conn, home).get('name') or 'el grupo'}»"
        conn.execute("DELETE FROM nudges WHERE chat = ? AND person = ? AND text = ?", (chat, person, text))
        conn.execute("INSERT INTO nudges(chat, person, name, text, clock, by, asker, next) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (chat, person, name, text, clock, by, aliases(ids)[0], iso(first)))
    return {"message": f"Programado: le escribo por privado a {name or 'ese número'} todos los días a las {clock}, desde el "
                       f"{human(first, settings.tz())}, hasta que me diga que ya lo hizo. Dilo así."}


def _is(person: str, ids: list[str]) -> bool:
    return bool(set(aliases([person])) & set(aliases(ids)))


def _here(conn: sqlite3.Connection, chat: str, ids: list[str]) -> list[sqlite3.Row]:
    private = not chat.endswith("@g.us")
    return [r for r in conn.execute("SELECT * FROM nudges ORDER BY id")
            if r["chat"] == chat or private and (_is(r["person"], ids) or _is(r["asker"], ids))]


def finish(chat: str, ids: list[str], nudge_id: int, done: bool) -> dict:
    with connect() as conn:
        rows = [r for r in _here(conn, chat, ids) if _is(r["person"], ids) or _is(r["asker"], ids)]
        rows = [r for r in rows if r["id"] == nudge_id] if nudge_id else rows
        if not rows:
            raise group.GroupError("aquí no hay un aviso diario que esta persona pueda parar: solo lo para quien lo "
                                   "recibe o quien lo pidió.")
        if len(rows) > 1:
            raise group.GroupError("hay varios avisos diarios: di cuál con «nudge_id». "
                                   + "; ".join(f"{r['id']}: «{r['text']}»" for r in rows))
        row = rows[0]
        conn.execute("DELETE FROM nudges WHERE id = ?", (row["id"],))
    if row["chat"] != chat and not _is(row["asker"], ids):
        name = row["name"] or "Esa persona"
        try:
            group.notify(row["chat"], f"✅ {name} ya lo hizo: «{row['text']}». Dejo de recordárselo." if done else
                         f"{name} me pidió que no le recuerde más esto: «{row['text']}». Ya no le escribo.")
        except bridge.BridgeError as exc:
            log.warning("el fin de un aviso diario no llegó a quien lo pidió: %s", exc)
    return {"message": f"Listo, ya no sale más el aviso «{row['text']}». Dilo en una línea."}


def context(chat: str, ids: list[str]) -> str:
    with connect() as conn:
        rows = _here(conn, chat, ids)
    if not rows:
        return ""
    lines = [f"- [{r['id']}] a {r['name'] or 'un número sin nombre'}{' (quien te escribe)' if _is(r['person'], ids) else ''}, "
             f"de parte de {r['by']}, a las {r['clock']}: «{r['text']}» "
             f"({'enviado ' + str(r['sent']) + (' vez' if r['sent'] == 1 else ' veces') if r['sent'] else 'todavía no sale'})"
             for r in rows]
    return "Avisos diarios que mandas hasta que la persona lo haga (`group_nudge`):\n" + "\n".join(lines)


def _written(row: sqlite3.Row) -> str:
    text = row["text"][:1].upper() + row["text"][1:]
    if row["sent"]:
        return f"⏰ (De {row['by']}) {text}\n\n¿Ya lo hiciste?"
    return (f"(De {row['by']}) {text}\n\nTe lo recuerdo todos los días a las {row['clock']} hasta que me digas que ya lo "
            "hiciste. Si no quieres que te escriba, dímelo y paro.")


def send_due(now: datetime) -> None:
    with connect() as conn:
        due = conn.execute("SELECT * FROM nudges WHERE next <= ? ORDER BY next", (iso(now),)).fetchall()
    for row in due:
        on_time = now - (parse(row["next"]) or now) < TOO_LATE
        try:
            if on_time:
                group.notify(jid(row["person"]), _written(row))
        except bridge.BridgeError:
            continue
        with connect() as conn:
            conn.execute("UPDATE nudges SET next = ?, sent = sent + ? WHERE id = ?",
                         (iso(_following(row["clock"], now)), on_time, row["id"]))
