"""What Anton is in each group and how the group changes it: its brain (what it understood), roles, goals,
corrections, mode and color; the polls that decide; the pages it builds; the context each turn ends with; and the
rounds where it looks at the group on its own.

Who decides: WhatsApp's own group admins, plus whoever added Anton. A change asked by anyone else becomes a poll
where only an admin's vote counts. By default Anton proposes and waits for a yes; in yolo mode it acts and tells after.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import secrets
import sqlite3
import zlib
from datetime import datetime, timedelta

from . import bridge, moderation, settings
from .store import (DEFAULT_COLOR, aliases, bare, connect, groups_of, human, is_admin, iso, jid, known, load, name_of,
                    note_sent, parse, plain, save, add_message, admins)

log = logging.getLogger("anton")

MODES = ("normal", "yolo")
COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
TURN_TTL = timedelta(minutes=30)
PAGE_TTL = timedelta(days=2)
MAX_OPTIONS = 12
MAX_SCORE = 99999
MAX_ADDED_ROLES = 20
COLOR_NAMES = {"#346BF1": "azul", "#CDB98A": "arena", "#D4A28C": "terracota", "#C99AAE": "rosa", "#B5A8D6": "lila",
               "#9FB4CC": "celeste", "#9CBFA6": "verde", "#D9D3CA": "crema"}
ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}(?!\d)")
CHANGE_KINDS = ("role_propose", "role_on", "role_off", "role_add", "goal_add", "goal_done", "correction", "mode",
                "color", "brain")
FREE_KINDS = ("role_propose", "brain")  # Anton's own notes and proposals: they change nothing until an admin says so
SECTION_TYPES = ("list", "calendar", "checklist", "quiz", "table", "text", "people")


class GroupError(Exception):
    pass


# -- turns: a message Anton owes a conversation ----------------------------------------------------------------


def queue_turn(chat: str, text: str) -> None:
    """A message for Anton's own conversation in `chat`, as if someone there had written it (loop.py injects it)."""
    with connect() as conn:
        conn.execute("INSERT INTO turns(chat, text, expires) VALUES (?, ?, ?)",
                     (chat, text, iso(settings.now() + TURN_TTL)))


# -- joining and leaving ---------------------------------------------------------------------------------------

INTRO = ("Hola 👋 Soy Anton, un bot. Desde hoy soy uno más en «{name}».\n\n"
         "Para ponerme al día leo lo que ya hablaron. Si no me compartieron los mensajes anteriores, mándenme el "
         "chat exportado (info del grupo → Exportar chat → Sin archivos) y llego con algo ya hecho.\n\n"
         "Me hablan con @Anton o respondiendo a un mensaje mío.")

HISTORY_TURN = ("[Sistema: {who} te pasó el historial del grupo. Ya quedó guardado: {messages} mensajes de "
                "{people} personas, del {start} al {end}. Léelo con group_history (empieza por las estadísticas y "
                "luego busca lo que se repite), guarda lo que entendiste con group_update «brain», propone tus cargos "
                "con group_update role_propose y mándale a cada admin la página para elegirlos (group_page con "
                "kind=config). Después escribe en el grupo un solo mensaje corto, de unas 10 líneas: qué es el "
                "grupo, quién es quién, lo principal que quedó sin resolver y tus cargos; el detalle (lo que se "
                "repite, cada pendiente, quién nunca escribe) va en una página. Si con lo que leíste puedes dejar "
                "algo hecho (un calendario, una lista), hazlo con group_page y entrégalo en ese mismo turno.]")


def added(chat: str, by: list[str], now: datetime) -> str:
    """Anton was just added to a group: its greeting, once (a re-add after a removal greets again)."""
    with connect() as conn:
        data = load(conn, chat)
        greeted = bool(data.get("joined_at")) and not data.get("left_at")
        data.update(joined_at=iso(now), added_by=aliases(by), left_at=None, admins={})
        save(conn, chat, data)
        admins(conn, chat, now)
        data = load(conn, chat)
    if greeted or data.get("history"):  # a history shared on adding Anton: reading it is the greeting
        return ""
    return INTRO.format(name=data.get("name") or "este grupo")


def removed(chat: str, now: datetime) -> None:
    with connect() as conn:
        if known(conn, chat):
            data = load(conn, chat)
            data["left_at"] = iso(now)
            save(conn, chat, data)


def history_turn(result: dict, who: str) -> str:
    def day(value):
        at = parse(value)
        return at.astimezone(settings.tz()).strftime("%d/%m/%Y") if at else "?"
    return HISTORY_TURN.format(who=who or "Alguien", messages=result.get("messages", 0), people=result.get("people", 0),
                               start=day(result.get("from")), end=day(result.get("to")))


# -- changes ---------------------------------------------------------------------------------------------------


def _role(data: dict, title: str) -> dict | None:
    want = plain(title)
    return next((r for r in data["roles"] if plain(r["title"]) == want), None)


def apply(data: dict, change: dict, who: str, now: datetime) -> str:
    kind, value = change.get("kind"), str(change.get("value") or "").strip()
    note = str(change.get("note") or "").strip()
    stamp = {"by": who, "at": iso(now)}
    if kind == "brain":
        data["brain"] = value[:6000]
        return "guardé lo que entendí del grupo"
    if kind in ("role_propose", "role_add", "role_on"):
        role = _role(data, value)
        state = "propuesto" if kind == "role_propose" else "activo"
        if role is None:
            data["roles"].append({"title": value[:120], "state": state, "note": note[:300], **stamp})
        elif kind != "role_propose" or role["state"] != "activo":
            role.update(state=state, **({"note": note[:300]} if note else {}), **stamp)
        return f"cargo «{value}» {state}"
    if kind == "role_off":
        role = _role(data, value)
        if role is None:
            raise GroupError(f"no tengo un cargo «{value}».")
        role.update(state="apagado", **stamp)
        return f"cargo «{role['title']}» apagado"
    if kind == "goal_add":
        data["goals"].append({"text": value[:300], "state": "activa", **stamp})
        return f"meta «{value}»"
    if kind == "goal_done":
        goal = next((g for g in data["goals"] if plain(g["text"]) == plain(value)), None)
        if goal is None:
            raise GroupError(f"no tengo la meta «{value}».")
        goal.update(state="cerrada", **stamp)
        return f"meta «{goal['text']}» cerrada"
    if kind == "correction":
        data["corrections"].append({"text": value[:500], **stamp})
        return f"corrección anotada: «{value}»"
    if kind == "mode":
        data["mode"] = "yolo" if "yolo" in plain(value) else "normal"
        return ("modo yolo: actúo solo y aviso después" if data["mode"] == "yolo"
                else "modo normal: propongo y espero un sí")
    if kind == "color":
        if not COLOR_RE.match(value):
            raise GroupError("el color va como #RRGGBB.")
        data["color"] = value.upper()
        return f"color de mis páginas: {value.upper()}"
    raise GroupError(f"no conozco el cambio «{kind}».")


def describe(change: dict) -> str:
    kind, value = change.get("kind"), change.get("value")
    return {"role_add": f"agregar el cargo «{value}»", "role_on": f"activar el cargo «{value}»",
            "role_off": f"apagar el cargo «{value}»", "goal_add": f"sumar la meta «{value}»",
            "goal_done": f"cerrar la meta «{value}»", "correction": f"anotar la corrección «{value}»",
            "mode": "pasar a modo yolo" if "yolo" in plain(value) else "volver al modo normal",
            "color": f"pasar mis páginas a color {COLOR_NAMES.get(str(value).upper(), value)}"}.get(kind, str(value))


# -- polls -----------------------------------------------------------------------------------------------------


def send_poll(chat: str, question: str, options: list[str], decision: dict, now: datetime) -> str:
    try:
        poll = bridge.poll(chat, question, options)
    except bridge.BridgeError as exc:
        raise GroupError(f"WhatsApp no aceptó la encuesta ({exc}); inténtalo en un rato.") from None
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO decisions(poll, chat, data, at) VALUES (?, ?, ?, ?)",
                     (poll, chat, json.dumps({**decision, "question": question, "options": options, "votes": {}},
                                             ensure_ascii=False), iso(now)))
        add_message(conn, chat, now, f"[encuesta] {question} · " + " / ".join(options), sender="anton", name="Anton",
                    source="anton")
    return poll


def _store(conn: sqlite3.Connection, poll: str, d: dict) -> None:
    conn.execute("UPDATE decisions SET data = ? WHERE poll = ?", (json.dumps(d, ensure_ascii=False), poll))


def vote(chat: str, poll: str, option: str, voters: list[str], now: datetime) -> str:
    """A vote on one of Anton's polls; what to say right away, if anything. A «decide» poll is settled by the first
    vote that counts (only an admin's when `who` is admins); a «tally» poll keeps the count. What was decided goes
    back to the conversation as a turn, so Anton carries on with it."""
    with connect() as conn:
        row = conn.execute("SELECT chat, data FROM decisions WHERE poll = ?", (poll,)).fetchone()
        if row is None:
            return ""
        d = json.loads(row["data"])
        if row["chat"] != chat:
            return ""
        option = option if option in d.get("options", []) else ""
        voter = aliases(voters)[0] if aliases(voters) else ""
        known_name = name_of(conn, chat, voters)
        name = known_name or ("un admin" if d.get("who") == "admins" else "alguien")
        if d.get("kind") == "tally":
            if option:
                d["votes"][voter] = option
            else:
                d["votes"].pop(voter, None)
            _store(conn, poll, d)
            return ""
        if d.get("decided") or not option:
            return ""
        if d.get("who") == "admins" and not is_admin(conn, chat, voters, now):
            if d.get("warned"):
                return ""
            d["warned"] = True
            _store(conn, poll, d)
            return f"{known_name}, ahí solo cuenta el voto de un admin." if known_name else "Ahí solo cuenta el voto de un admin."
        d.update(decided=option, by=name, at=iso(now))
        applied = ""
        if d.get("changes") and option == d["options"][0]:
            data = load(conn, chat)
            applied = "; ".join(apply(data, c, d.get("proposer_name") or name, now) for c in d["changes"])
            save(conn, chat, data)
        _store(conn, poll, d)
    text = f"[Sistema: en la encuesta «{d['question']}», {name} votó «{option}»."
    if applied:
        text += f" Ya quedó aplicado: {applied}. Anúncialo en una línea."
    elif d.get("changes"):
        text += " El cambio no se aplica. Dilo en una línea, sin insistir."
    elif d.get("action"):
        text += (f" Lo que propusiste hacer si decían que sí: {d['action']}. Si eligieron eso, hazlo ahora y cuenta "
                 "qué hiciste; si no, dilo en una línea.")
    queue_turn(chat, text + "]")
    return ""


# -- pages -----------------------------------------------------------------------------------------------------


def encode(data: dict) -> str:
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)  # the page reads it with DecompressionStream("deflate-raw")
    raw = packer.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()) + packer.flush()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def page_url(data: dict) -> str:
    return f"{settings.public_url()}/g/#d={encode(data)}"


def clean_sections(sections) -> list[dict]:
    if not isinstance(sections, list) or not sections:
        raise GroupError("la página necesita al menos una sección.")
    out = []
    for s in sections[:20]:
        if not isinstance(s, dict) or s.get("type") not in SECTION_TYPES:
            raise GroupError(f"cada sección lleva «type»: {', '.join(SECTION_TYPES)}.")
        items = s.get("items") or []
        if not isinstance(items, list):
            raise GroupError("«items» es una lista.")
        if s["type"] == "quiz":
            for q in items:
                options = q.get("options") if isinstance(q, dict) else None
                if not isinstance(options, list) or not 2 <= len(options) <= 6 or type(q.get("answer")) is not int \
                        or not 0 <= q["answer"] < len(options):
                    raise GroupError("cada pregunta del quiz lleva 2 a 6 «options» y «answer», el índice de la correcta.")
        if s["type"] == "calendar" and any(
                not isinstance(e, dict) or e.get("date") and not ISO_DAY.match(str(e["date"])) for e in items):
            raise GroupError("cada fecha del calendario lleva «date» como YYYY-MM-DD; la hora va en «time».")
        if s["type"] == "table" and not (isinstance(s.get("columns"), list) and isinstance(s.get("rows"), list)
                                         and all(isinstance(row, list) for row in s["rows"])):
            raise GroupError("la tabla lleva «columns», una lista, y «rows», una lista de listas en ese orden.")
        out.append(s)
    return out


def open_box(conn: sqlite3.Connection, chat: str, person: str, name: str, now: datetime) -> str:
    box = secrets.token_urlsafe(18)
    conn.execute("INSERT INTO boxes(id, chat, person, name, expires) VALUES (?, ?, ?, ?, ?)",
                 (box, chat, person, name, iso(now + PAGE_TTL)))
    return box


def config_page(data: dict, box: str) -> dict:
    return {"k": "config", "g": data.get("name") or "", "c": data.get("color") or DEFAULT_COLOR, "t": "Mis cargos",
            "brain": data.get("brain") or "", "mode": data.get("mode"), "box": box,
            "roles": [{"t": r["title"], "on": r["state"] != "apagado", "n": r.get("note") or ""} for r in data["roles"]]}


def apply_page(box: str, body: dict, now: datetime) -> tuple[str, str]:
    """What an admin saved on the config page: (the group, what to tell it). A mailbox works once, for PAGE_TTL."""
    with connect() as conn:
        row = conn.execute("SELECT * FROM boxes WHERE id = ?", (box,)).fetchone()
        if row is None or row["used"] or (parse(row["expires"]) or now) < now:
            raise GroupError("este enlace ya no sirve: pídele otro a Anton.")
        chat, who = row["chat"], row["name"] or "Un admin"
        data = load(conn, chat)
        wanted = {plain(str(r.get("t") or "")): bool(r.get("on")) for r in body.get("roles") or [] if isinstance(r, dict)}
        for role in data["roles"]:
            if plain(role["title"]) in wanted:
                role.update(state="activo" if wanted[plain(role["title"])] else "apagado", by=who, at=iso(now))
        for title in [str(t).strip() for t in body.get("add") or []][:MAX_ADDED_ROLES]:
            if title:
                apply(data, {"kind": "role_add", "value": title}, who, now)
        fix = str(body.get("fix") or "").strip()[:500]
        if fix:
            apply(data, {"kind": "correction", "value": fix}, who, now)
        if body.get("mode") in MODES:
            data["mode"] = body["mode"]
        if COLOR_RE.match(str(body.get("color") or "")):
            data["color"] = str(body["color"]).upper()
        save(conn, chat, data)
        conn.execute("UPDATE boxes SET used = ? WHERE id = ?", (iso(now), box))
    on = [r["title"] for r in data["roles"] if r["state"] == "activo"]
    text = ("Hecho ✅ Desde hoy me encargo de:\n" + "\n".join(f"• {t}" for t in on)) if on else \
        "Listo, me quedo sin cargos por ahora. Cuando me necesiten, me dicen."
    if fix:
        text += f"\n\nTambién anoté esta corrección: «{fix}»"
    if data["mode"] == "yolo":
        text += "\n\nQuedé en modo yolo: hago las cosas y les cuento después."
    return chat, text


# -- the dino: a game page with one ranking per group ----------------------------------------------------------


def dino_page(conn: sqlite3.Connection, chat: str, data: dict) -> dict:
    conn.execute("INSERT OR IGNORE INTO dino_boards(chat, id) VALUES (?, ?)", (chat, secrets.token_urlsafe(18)))
    board = conn.execute("SELECT id FROM dino_boards WHERE chat = ?", (chat,)).fetchone()["id"]
    return {"k": "dino", "g": data.get("name") or "", "c": data.get("color"), "t": "Dino", "board": board}


def send_dino(chat: str, now: datetime, text: str = "", button: str = "") -> None:
    with connect() as conn:
        page = dino_page(conn, chat, load(conn, chat))
    text = text or "🦖 A ver quién llega más lejos. El ranking es solo de este grupo."
    bridge.page(chat, text, button if 0 < len(button) <= 20 else "🦖 Jugar", page_url(page))
    note_sent(chat, f"{text} [página: Dino]", now)


def dino_ranking(conn: sqlite3.Connection, chat: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT name, score FROM dino_scores WHERE chat = ? "
                                          "ORDER BY score DESC, at LIMIT 10", (chat,))]


def dino_board(board: str, now: datetime, played: dict | None = None) -> list[dict]:
    with connect() as conn:
        row = conn.execute("SELECT chat FROM dino_boards WHERE id = ?", (board,)).fetchone()
        if row is None:
            raise GroupError("este juego no tiene ranking.")
        if played is not None:
            printable = "".join(c for c in str(played.get("name") or "") if c.isprintable())
            name, score = " ".join(printable.split())[:24], played.get("score")
            if not name or type(score) is not int or not 0 < score <= MAX_SCORE:
                raise GroupError("faltan «name» y «score».")
            conn.execute("INSERT INTO dino_scores(chat, player, name, score, at) VALUES (?, ?, ?, ?, ?) "
                         "ON CONFLICT(chat, player) DO UPDATE SET name = excluded.name, score = excluded.score, "
                         "at = excluded.at WHERE excluded.score > dino_scores.score",
                         (row["chat"], plain(name) or name, name, score, iso(now)))
        return dino_ranking(conn, row["chat"])


# -- what a turn needs to know ---------------------------------------------------------------------------------


def line(row) -> str:
    at = parse(row["at"])
    when = at.astimezone(settings.tz()).strftime("%d/%m %H:%M") if at else "?"
    return f"[{when}] {row['name'] or row['sender'] or '?'}: {row['text'][:500]}"


def _tally(poll: dict) -> str:
    counts: dict[str, int] = {}
    for option in poll.get("votes", {}).values():
        counts[option] = counts.get(option, 0) + 1
    return ", ".join(f"{o}: {counts.get(o, 0)}" for o in poll.get("options", []))


def context(chat: str, ids: list[str], name: str, now: datetime) -> str:
    """The end of each turn's prompt: the clock, the group as Anton understands it, who writes and whether they are
    an admin, and what was said since Anton last spoke (it hears the whole group). In a private chat, the person's
    groups."""
    tz = settings.tz()
    clock = f"Ahora: {human(now, tz)} de {now.astimezone(tz).year}."
    if not chat.endswith("@g.us"):
        return "\n\n".join([clock, f"Estás en el chat privado de {name or 'esta persona'}.",
                            "Sus grupos contigo: " + json.dumps(mine(ids, now), ensure_ascii=False)])
    with connect() as conn:
        admin = is_admin(conn, chat, ids, now)
        data = load(conn, chat)
        last_anton = conn.execute("SELECT MAX(id) m FROM messages WHERE chat = ? AND source = 'anton'",
                                  (chat,)).fetchone()["m"]
        rows = conn.execute("SELECT * FROM messages WHERE chat = ? AND id > ? AND source <> 'anton' "
                            "ORDER BY id DESC LIMIT 40", (chat, last_anton or 0)).fetchall()
        polls = [json.loads(r["data"]) for r in conn.execute(
            "SELECT data FROM decisions WHERE chat = ? ORDER BY at DESC LIMIT 5", (chat,))]
        admin_names = [name_of(conn, chat, p["ids"]) or "+" + min(p["ids"], key=len)
                       for p in data.get("participants") or [] if p.get("admin")]
        ranking = dino_ranking(conn, chat)
        moderated = moderation.recent(conn, chat, now)
    roles = [f"- {r['title']} ({r['state']})" + (f": {r['note']}" if r.get("note") else "") for r in data["roles"]]
    goals = [f"- {g['text']} (puesta por {g.get('by', '?')})" for g in data["goals"] if g.get("state") == "activa"]
    fixes = [f"- «{c['text']}» ({c.get('by', '?')})" for c in data["corrections"][-10:]]
    history = data.get("history")
    parts = [clock,
             f"Grupo: «{data.get('name') or 'sin nombre'}». Modo: {data['mode']} "
             f"({'actúas solo y avisas después' if data['mode'] == 'yolo' else 'propones y esperas un sí'}).",
             f"Te escribe: {name or 'alguien'} ({'admin' if admin else 'no es admin'}). "
             f"Admins: {', '.join(admin_names) or 'no sé'}. "
             f"Tú {'eres' if (data.get('admins') or {}).get('anton') else 'no eres'} admin.",
             "Lo que entendiste del grupo:\n" + (data["brain"] or (
                 "(todavía nada guardado: lee el historial con group_history antes de opinar)" if history else
                 "(todavía nada: nadie te pasó el historial. Pídelo una vez, sin insistir.)"))]
    if history:
        parts.append(f"Historial guardado: {history.get('messages')} mensajes ({str(history.get('from'))[:10]} a "
                     f"{str(history.get('to'))[:10]}).")
    parts.append("Tus cargos:\n" + ("\n".join(roles) or "(ninguno todavía)"))
    if goals:
        parts.append("Metas del grupo:\n" + "\n".join(goals))
    if fixes:
        parts.append("Correcciones que te hicieron (tienen prioridad sobre lo que creías):\n" + "\n".join(fixes))
    open_polls = [p for p in polls if not p.get("decided")]
    if open_polls:
        parts.append("Encuestas tuyas abiertas:\n" + "\n".join(
            f"- «{p['question']}»" + (f" votos: {_tally(p)}" if p.get("kind") == "tally" else " (esperando)")
            for p in open_polls))
    if moderated:
        parts.append("Lo que te pidieron hacer como admin en las últimas 24 horas:\n" + "\n".join(moderated))
    if ranking:
        parts.append("Ranking del dino en este grupo:\n" + "\n".join(
            f"{i}. {r['name']}: {r['score']}" for i, r in enumerate(ranking, 1)))
    if rows:
        parts.append("Lo que se dijo en el grupo desde tu último mensaje (lo oíste aunque no te llamaran):\n"
                     + "\n".join(line(r) for r in reversed(rows)))
    return "\n\n".join(parts)


def mine(ids: list[str], now: datetime) -> dict:
    """One person's side of every group Anton shares with them, and what Anton told them privately."""
    out = []
    with connect() as conn:
        for chat in groups_of(conn, ids):
            data = load(conn, chat)
            polls = [json.loads(r["data"]) for r in conn.execute(
                "SELECT data FROM decisions WHERE chat = ? ORDER BY at DESC LIMIT 5", (chat,))]
            recent = conn.execute("SELECT * FROM messages WHERE chat = ? AND at >= ? ORDER BY id DESC LIMIT 15",
                                  (chat, iso(now - timedelta(days=7)))).fetchall()
            reminders = conn.execute("SELECT text, at FROM reminders WHERE chat = ? ORDER BY at LIMIT 5",
                                     (chat,)).fetchall()
            out.append({"grupo": data.get("name"), "lo_que_es": (data.get("brain") or "")[:600],
                        "cargos_de_anton": [r["title"] for r in data["roles"] if r["state"] == "activo"],
                        "metas": [g["text"] for g in data["goals"] if g.get("state") == "activa"],
                        "encuestas_abiertas": [p["question"] for p in polls if not p.get("decided")],
                        "recordatorios": [f"{human(parse(r['at']), settings.tz())}: {r['text']}" for r in reminders],
                        "ultimos_mensajes": [line(r) for r in reversed(recent)]})
        private = []
        for i in aliases(ids):
            private += [line(r) for r in conn.execute(
                "SELECT * FROM messages WHERE chat = ? AND source = 'anton' ORDER BY id DESC LIMIT 10", (jid(i),))]
    return {"grupos": out, "lo_que_anton_te_escribio_por_privado": private[:10]}


# -- rounds: Anton looks at the group on its own ---------------------------------------------------------------

ROUND_TURN = ("[Sistema: ronda. Nadie te llamó: es tu momento de mirar el grupo como un miembro más. Lo que se dijo "
              "desde tu último mensaje está al final de este turno. Revisa tus cargos activos y tus metas: si algo te "
              "toca (una pregunta que quedó sin respuesta y sabes contestar, algo que tus cargos piden, un paso hacia "
              "una meta), {mode} Si nada te toca, responde exactamente [SILENT] y nada más.]")


def rounds(now: datetime) -> list[str]:
    """Each group with an active role that went quiet after new messages gets a round, at most once per ROUND_EVERY:
    a turn where Anton reads what was said and acts on its roles, or stays silent."""
    quiet, every = settings.seconds("ANTON_ROUND_QUIET", 600), settings.seconds("ANTON_ROUND_EVERY", 3600)
    started = []
    with connect() as conn:
        for row in conn.execute("SELECT chat, data FROM groups").fetchall():
            chat, data = row["chat"], json.loads(row["data"])
            if data.get("left_at") or not any(r.get("state") == "activo" for r in data.get("roles") or []):
                continue
            last = conn.execute("SELECT MAX(id) i, MAX(at) a FROM messages WHERE chat = ? AND source = 'live'",
                                (chat,)).fetchone()
            anton = conn.execute("SELECT MAX(id) i FROM messages WHERE chat = ? AND source = 'anton'", (chat,)).fetchone()
            last_at = parse(last["a"])
            if not last["i"] or (anton["i"] or 0) > last["i"] or last_at is None or now - last_at < quiet:
                continue
            if last["i"] <= int(data.get("round_seen") or 0):
                continue
            if (parse(data.get("round_at")) or now - every) > now - every:
                continue
            data.update(round_at=iso(now), round_seen=last["i"])
            save(conn, chat, data)
            started.append((chat, data.get("mode")))
    for chat, mode in started:
        queue_turn(chat, ROUND_TURN.format(mode="hazlo ya con tus herramientas y cuenta después en una línea qué "
                                                "hiciste." if mode == "yolo" else
                                           "propónlo en una línea y, si hace falta un sí, pregunta con group_ask."))
    return [c for c, _ in started]


def captain_chat() -> str:
    own = set(aliases([settings.captain()]))
    with connect() as conn:
        chats = [r["chat"] for r in conn.execute("SELECT chat FROM sessions") if not r["chat"].endswith("@g.us")
                 and bare(r["chat"]) in own]
    if not chats:
        raise GroupError("el capitán todavía no le ha escrito a Anton por privado.")
    return chats[0]


def notify(chat: str, text: str) -> None:
    """Something Anton says on its own (not a model reply): to WhatsApp and to that chat's journal."""
    bridge.send(chat, text)
    note_sent(chat, text)
