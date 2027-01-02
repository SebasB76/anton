from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta

from . import bridge, secrecy, settings
from .store import add_message, aliases, bare, connect, iso, name_of, note_sent, own_ids, parse, plain

log = logging.getLogger("anton")

CONFIRM_FOR = timedelta(minutes=10)
WHATSAPP_DELETES_FOR = timedelta(days=2)
QUESTION_LIMIT = 255
NAME_LIMIT = 100
DESCRIPTION_LIMIT = 2048
YES, NO = "✅ Sí, hazlo", "❌ No"
YES_WORDS, NO_WORDS = ("si", "confirmo", "si confirmo"), ("no", "cancela", "cancelar")
ERASED = "[mensaje borrado]"
PERSON_ACTIONS = {
    "remove_person": ("remove", "sacar a {who} del grupo", "Saqué a {who} del grupo."),
    "add_person": ("add", "agregar a {who} al grupo", "Agregué a {who} al grupo."),
    "make_admin": ("promote", "hacer admin a {who}", "{who} ya es admin."),
    "remove_admin": ("demote", "quitarle el admin a {who}", "{who} ya no es admin."),
}
ACTIONS = ("delete_message", *PERSON_ACTIONS, "rename_group", "describe_group")
STATES = {"pending": "espera confirmación", "running": "en curso", "done": "hecho", "cancelled": "cancelado",
          "expired": "caducó sin confirmar", "failed": "falló", "unknown": "WhatsApp no dijo si quedó"}
REFUSALS = {401: "no tengo permiso para eso", 403: "WhatsApp no lo permite: puede ser la privacidad de esa persona o "
            "que ya no soy admin", 404: "WhatsApp no encontró a esa persona", 408: "esa persona salió hace poco y todavía "
            "no se le puede agregar", 409: "esa persona ya está en el grupo"}


class ModerationError(Exception):
    pass


class Room:
    def __init__(self, chat: str):
        meta = bridge.group(chat)
        if not meta.get("participants"):
            raise ModerationError("WhatsApp no me dijo quién es admin del grupo; inténtalo en un rato.")
        self.chat, self.name = chat, str(meta.get("subject") or "este grupo")
        self.people = [{"jid": p["id"], "phone": bare(p.get("phone")), "admin": bool(p.get("admin")),
                        "ids": {bare(i) for i in (p.get("id"), p.get("phone"), p.get("lid")) if i}}
                       for p in meta["participants"]]

    def member(self, ids) -> dict | None:
        wanted = set(aliases(ids))
        return next((p for p in self.people if p["ids"] & wanted), None)

    def admin(self, ids) -> bool:
        member = self.member(ids)
        return bool(member and member["admin"])

    def anton_is_admin(self) -> bool:
        return self.admin(own_ids())


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:max(limit - 1, 0)].rstrip() + "…"


def _when(value) -> str:
    return parse(value).astimezone(settings.tz()).strftime("%d/%m a las %H:%M")


def _label(conn: sqlite3.Connection, chat: str, member: dict) -> str:
    name, tail = _clip(name_of(conn, chat, member["ids"]), 40), member["phone"][-4:]
    return (f"{name} (…{tail})" if tail else name) if name else f"+{member['phone']}" if tail else "alguien sin nombre"


def _find_member(conn: sqlite3.Connection, room: Room, who: str) -> dict:
    number, want = re.sub(r"\D", "", who), plain(who)
    if len(number) >= 8:
        found = [m for m in [room.member([number])] if m]
    else:
        found = [p for p in room.people if want and want in plain(name_of(conn, room.chat, p["ids"]))]
    if not found:
        raise ModerationError(f"no encuentro a «{who}» en el grupo: pide que respondan a un mensaje suyo o que den su número.")
    if len(found) > 1:
        raise ModerationError(f"hay varios «{who}»: " + ", ".join(_label(conn, room.chat, p) for p in found)
                              + ". Pregunta cuál y pide que respondan a un mensaje de esa persona.")
    return found[0]


def _find_message(conn: sqlite3.Connection, args: dict, room: Room, asked: sqlite3.Row,
                  reply: sqlite3.Row | None, now: datetime) -> dict:
    chosen, words, person = args.get("message_id"), plain(args.get("message") or ""), str(args.get("person") or "").strip()
    if reply and not chosen:
        if reply["mine"]:
            return {"target": reply["quoted"], "mine": True, "author": "", "who": "Anton", "text": reply["text"],
                    "at": ""}
        rows = conn.execute("SELECT * FROM messages WHERE chat = ? AND key = ? AND source = 'live'",
                            (room.chat, reply["quoted"])).fetchall()
        if not rows:
            raise ModerationError("ese mensaje es de antes de que yo llegara: no puedo borrarlo.")
    elif chosen:
        rows = conn.execute("SELECT * FROM messages WHERE chat = ? AND id = ? AND source = 'live'",
                            (room.chat, int(chosen))).fetchall()
        if not rows:
            raise ModerationError("no hay un mensaje con ese id en este grupo.")
    elif words or person:
        member = _find_member(conn, room, person) if person else None
        recent = conn.execute("SELECT * FROM messages WHERE chat = ? AND source = 'live' AND id <> ? AND at >= ? "
                              "ORDER BY id DESC", (room.chat, asked["id"], iso(now - WHATSAPP_DELETES_FOR))).fetchall()
        rows = [r for r in recent if r["text"] != ERASED and words in plain(r["text"])
                and (member is None or set(aliases([r["sender"]])) & member["ids"])]
        if not rows:
            raise ModerationError("no encontré ese mensaje en los últimos dos días. Pide que respondan al mensaje que "
                                  "quieren borrar.")
        if len(rows) > 1:
            options = "\n".join(f"{r['id']} · {_when(r['at'])}, {r['name'] or 'alguien'}: "
                                + (secrecy.HIDDEN if secrecy.sensitive(r["text"]) else _clip(r["text"], 150)) for r in rows[:8])
            raise ModerationError("hay varios mensajes así. Si por lo que te pidieron está claro cuál es, llama otra vez "
                                  f"con su «message_id»; si no, pregunta cuál. Del más nuevo al más viejo:\n{options}")
    else:
        raise ModerationError("no sé cuál mensaje: pide que respondan al mensaje que quieren borrar.")
    row = rows[0]
    if row["text"] == ERASED:
        raise ModerationError("ese mensaje ya lo borré.")
    if parse(row["at"]) < now - WHATSAPP_DELETES_FOR:
        raise ModerationError("WhatsApp solo deja borrar para todos durante dos días, y ese mensaje es más viejo.")
    author = room.member([row["sender"]])
    return {"target": row["key"], "mine": False, "author": author["jid"] if author else row["sender"],
            "who": _label(conn, room.chat, author) if author else _clip(row["name"], 40) or "alguien",
            "text": row["text"], "at": row["at"]}


def _plan(conn: sqlite3.Connection, args: dict, room: Room, asked: sqlite3.Row, reply: sqlite3.Row | None,
          now: datetime) -> dict:
    action = args.get("action")
    if action == "delete_message":
        found = _find_message(conn, args, room, asked, reply, now)
        when = f" del {_when(found['at'])}" if found["at"] else ""
        return {"what": f"borrar para todos el mensaje de {found['who']}{when}", "excerpt": found["text"],
                "done": f"Borré el mensaje de {found['who']}{when}.",
                "command": {"action": "delete", **{k: found[k] for k in ("target", "author", "mine")}}}
    if action in PERSON_ACTIONS:
        verb, what, done = PERSON_ACTIONS[action]
        who = str(args.get("person") or "").strip()
        if action == "add_person":
            number = re.sub(r"\D", "", who)
            if len(number) < 8:
                raise ModerationError("para agregar a alguien necesito su número con el código del país.")
            if room.member([number]):
                raise ModerationError("esa persona ya está en el grupo.")
            jid, label = f"{number}@s.whatsapp.net", f"+{number}"
        else:
            if not who and reply and not reply["mine"]:
                author = conn.execute("SELECT sender FROM messages WHERE chat = ? AND key = ?",
                                      (room.chat, reply["quoted"])).fetchone()
                member = room.member([author["sender"]]) if author else None
                if member is None:
                    raise ModerationError("quien escribió ese mensaje ya no está en el grupo.")
            else:
                member = _find_member(conn, room, who)
            if member["ids"] & own_ids():
                raise ModerationError("eso me lo tienen que hacer a mí desde la info del grupo.")
            if action != "remove_person" and member["admin"] == (action == "make_admin"):
                raise ModerationError("esa persona ya es admin." if member["admin"] else "esa persona no es admin.")
            jid, label = member["jid"], _label(conn, room.chat, member)
        return {"what": what.format(who=label), "done": done.format(who=label), "command": {"action": verb, "person": jid}}
    text = str(args.get("text") or "").strip()
    if not text:
        raise ModerationError("falta «text»: el texto nuevo.")
    if action == "rename_group":
        text = " ".join(text.split())
        if len(text) > NAME_LIMIT:
            raise ModerationError(f"el nombre de un grupo lleva hasta {NAME_LIMIT} letras.")
        return {"what": f"cambiar el nombre del grupo a «{text}»", "done": f"El grupo ahora se llama «{text}».",
                "command": {"action": "subject", "text": text}}
    if action == "describe_group":
        if len(text) > DESCRIPTION_LIMIT:
            raise ModerationError(f"la descripción de un grupo lleva hasta {DESCRIPTION_LIMIT} letras.")
        return {"what": "cambiar la descripción del grupo por el texto de arriba", "done": "Cambié la descripción del grupo.",
                "before": f"Descripción nueva:\n\n{text}", "command": {"action": "description", "text": text}}
    raise ModerationError(f"«action» es una de: {', '.join(ACTIONS)}.")


def _without_secrets(plan: dict, args: dict, asked: str) -> dict:
    if not secrecy.sensitive(plan.get("excerpt"), args.get("message"), args.get("text"), asked):
        return plan
    quiet = {**plan, "what": secrecy.cover(plan["what"], True), "done": secrecy.cover(plan["done"], True)}
    if quiet.pop("excerpt", ""):
        quiet["warning"] = f" {secrecy.UNREPEATED}"
    if plan.get("before") and secrecy.sensitive(args.get("text")):
        quiet.update(what="cambiar la descripción del grupo", before=f"Hay una descripción nueva {secrecy.UNREPEATED}.")
    return quiet


def _question(plan: dict, room: Room, name: str, admin: bool) -> str:
    start = f"{_clip(name, 25)}, ¿confirmas? Voy a {plan['what']}" if admin else f"{_clip(name, 25)} pide {plan['what']}"
    end = f" en «{_clip(room.name, 25)}». " + ("" if admin else "Decide un admin. ") + "Caduca en 10 min."
    start += plan.get("warning", "")
    if plan.get("excerpt"):
        start += f": «{_clip(plan['excerpt'], QUESTION_LIMIT - len(start) - len(end) - 6)}»"
    return start + end


def _note(conn: sqlite3.Connection, action: int, event: str, now: datetime, ids=(), name: str = "", detail: str = "") -> None:
    conn.execute("INSERT INTO admin_log(action, at, event, person, name, detail) VALUES (?, ?, ?, ?, ?, ?)",
                 (action, iso(now), event, " ".join(aliases(ids)), name, detail))


def ask(args: dict, chat: str, ids: list[str], message: str, now: datetime) -> dict:
    room = Room(chat)
    with connect() as conn:
        asked = conn.execute("SELECT * FROM messages WHERE chat = ? AND key = ? AND source = 'live' AND at >= ?",
                             (chat, message, iso(now - CONFIRM_FOR))).fetchone()
        if asked is None:
            raise ModerationError("esto lo haces solo cuando alguien te lo acaba de pedir en el grupo.")
        reply = conn.execute("SELECT * FROM replies WHERE chat = ? AND key = ?", (chat, message)).fetchone()
        plan = _without_secrets(_plan(conn, args, room, asked, reply, now), args, asked["text"])
        if not plan["command"].get("mine") and not room.anton_is_admin():
            raise ModerationError("no soy admin de este grupo. Un admin me hace admin desde la info del grupo: toca mi "
                                  "nombre y «Designar como admin. del grupo».")
        name, admin = name_of(conn, chat, ids) or asked["name"] or "Alguien", room.admin(ids)
    question = _question(plan, room, name, admin)
    try:
        if plan.get("before"):
            bridge.send(chat, plan["before"])
            note_sent(chat, plan["before"], now)
        poll = bridge.poll(chat, question, [YES, NO])
    except bridge.BridgeError as exc:
        raise ModerationError(f"WhatsApp no aceptó la encuesta ({exc}); inténtalo en un rato.") from None
    with connect() as conn:
        action = conn.execute(
            "INSERT INTO admin_actions(chat, poll, what, done, command, asker, asker_name, asker_admin, at, expires) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (chat, poll, plan["what"], plan["done"], json.dumps(plan["command"], ensure_ascii=False),
             " ".join(aliases(ids)), name, admin, iso(now), iso(now + CONFIRM_FOR))).lastrowid
        _note(conn, action, "asked", now, ids, name, question)
        add_message(conn, chat, now, f"[encuesta] {question}", sender="anton", name="Anton", key=poll, source="anton")
    return {"message": "Todavía no está hecho: mandé una encuesta que ya dice qué voy a hacer y quién confirma, y al "
                       "confirmar lo hago y aviso yo solo. Responde exactamente [SILENT]."}


def answer_to(text: str) -> bool | None:
    said = plain(text).removeprefix("anton ").strip()
    return True if said in YES_WORDS else False if said in NO_WORDS else None


def waiting(chat: str, poll: str) -> bool:
    with connect() as conn:
        return conn.execute("SELECT 1 FROM admin_actions WHERE chat = ? AND poll = ?", (chat, poll)).fetchone() is not None


def _forget_command(conn: sqlite3.Connection, action: int) -> None:
    row = conn.execute("SELECT command FROM admin_actions WHERE id = ?", (action,)).fetchone()
    conn.execute("UPDATE admin_actions SET command = ? WHERE id = ?", (secrecy.spent_command(row["command"]), action))


def _claim(conn: sqlite3.Connection, action: int, state: str) -> bool:
    return bool(conn.execute("UPDATE admin_actions SET state = ? WHERE id = ? AND state = 'pending'",
                             (state, action)).rowcount)


def answer(chat: str, poll: str, yes: bool, ids: list[str], now: datetime) -> str:
    with connect() as conn:
        row = conn.execute("SELECT * FROM admin_actions WHERE chat = ? AND poll = ?", (chat, poll)).fetchone()
    if row is None or row["state"] not in ("pending", "expired") or not ids or set(aliases(ids)) & own_ids():
        return ""
    if parse(row["expires"]) <= now:
        expire(now)
        return "Eso ya caducó y no hice nada. Si todavía lo quieren, pídanmelo otra vez."
    try:
        room = Room(chat)
    except ModerationError as exc:
        return f"No hice nada: {exc} Para confirmar otra vez, respondan «sí» a la encuesta."
    admin, asker = room.admin(ids), bool(set(aliases(ids)) & set(row["asker"].split()))
    with connect() as conn:
        name = name_of(conn, chat, ids) or "Un admin"
        if not (admin and (asker or not row["asker_admin"]) if yes else admin or asker):
            warned = conn.execute("SELECT 1 FROM admin_log WHERE action = ? AND event = 'ignored'", (row["id"],)).fetchone()
            _note(conn, row["id"], "ignored", now, ids, name, "yes" if yes else "no")
            who = (f"el sí de {row['asker_name']}, que lo pidió y tiene que ser admin" if row["asker_admin"]
                   else "el sí de un admin")
            return "" if warned else f"{name}, para esto solo cuenta {who}."
        if not _claim(conn, row["id"], "running" if yes else "cancelled"):
            return ""
        _note(conn, row["id"], "confirmed" if yes else "cancelled", now, ids, name)
        if not yes:
            _forget_command(conn, row["id"])
    return _run(row, room, name) if yes else f"Cancelado, no hice nada. Lo canceló {name}."


def _run(row: sqlite3.Row, room: Room, name: str) -> str:
    command = json.loads(row["command"])
    try:
        if not command.get("mine") and not room.anton_is_admin():
            result = {"success": False, "status": 401}
        else:
            result = bridge.moderate(row["chat"], command)
        state = "done" if result.get("success") else "failed"
    except bridge.BridgeError as exc:
        result, state = {"error": str(exc)}, "unknown"
    detail = "" if state == "done" else json.dumps(result, ensure_ascii=False)
    with connect() as conn:
        conn.execute("UPDATE admin_actions SET state = ? WHERE id = ?", (state, row["id"]))
        _note(conn, row["id"], state, settings.now(), detail=secrecy.cover(detail))
        _forget_command(conn, row["id"])
        if state == "done" and command["action"] == "delete":
            conn.execute("UPDATE messages SET text = ? WHERE chat = ? AND key IN (?, ?)",
                         (ERASED, row["chat"], command["target"], row["poll"]))
            conn.execute("UPDATE replies SET text = '' WHERE chat = ? AND quoted = ?", (row["chat"], command["target"]))
    if state == "unknown":
        return f"WhatsApp no me respondió y no sé si quedó: {row['what']}. Revísenlo antes de pedírmelo otra vez."
    if state == "failed":
        return f"No pude {row['what']}: " + REFUSALS.get(result.get("status"), "WhatsApp no lo aceptó") + "."
    if command["action"] == "delete":
        _take_back(row["chat"], row["poll"])
    who = f"Lo pidió y confirmó {name}." if row["asker_admin"] else f"Lo pidió {row['asker_name']} y lo aprobó {name}."
    return f"Listo ✅ {row['done']} {who}"


def _take_back(chat: str, poll: str) -> None:
    try:
        bridge.moderate(chat, {"action": "delete", "target": poll, "mine": True})
    except bridge.BridgeError as exc:
        log.warning("la encuesta que cita el mensaje borrado sigue en el chat: %s", exc)


def expire(now: datetime) -> None:
    with connect() as conn:
        for row in conn.execute("SELECT id, state FROM admin_actions WHERE state IN ('pending', 'running') AND expires <= ?",
                                (iso(now),)).fetchall():
            state = "expired" if row["state"] == "pending" else "unknown"
            conn.execute("UPDATE admin_actions SET state = ? WHERE id = ?", (state, row["id"]))
            _note(conn, row["id"], state, now)
            _forget_command(conn, row["id"])


def recent(conn: sqlite3.Connection, chat: str, now: datetime) -> list[str]:
    rows = conn.execute("SELECT * FROM admin_actions WHERE chat = ? AND at >= ? ORDER BY id DESC LIMIT 5",
                        (chat, iso(now - timedelta(days=1)))).fetchall()
    return [f"- {_when(r['at'])}, {r['asker_name']}: {r['what']} ({STATES[r['state']]})" for r in reversed(rows)]


def audit(limit: int = 100) -> list[dict]:
    with connect() as conn:
        actions = conn.execute("SELECT * FROM admin_actions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{**{k: r[k] for k in ("id", "chat", "what", "state", "asker_name", "at")},
                 "log": [dict(e) for e in conn.execute("SELECT at, event, person, name, detail FROM admin_log "
                                                       "WHERE action = ? ORDER BY id", (r["id"],))]} for r in actions]
