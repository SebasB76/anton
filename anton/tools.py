"""The tools Anton's model calls. Each one reads the chat and the sender from the Hermes session of the turn it runs
in, never from its arguments, so a group can only ever touch itself."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from html import escape

from . import agent, bridge, fund, games, moderation, settings, watch
from . import project as project_channel
from .github import about, read
from .finance import CATEGORIES, NOT_HERE, answer
from .group import (CHANGE_KINDS, FREE_KINDS, MAX_OPTIONS, GroupError, apply, clean_sections, config_page,
                    describe, line, mine, open_box, page_url, send_game, send_poll)
from .store import MONTHS, admins, aliases, connect, groups_of, human, is_admin, iso, jid, load, name_of, note_sent, plain, save

log = logging.getLogger("anton")
NEIGHBORS = 3
NEIGHBOR_SIZE = 200
FOREIGN = re.compile(r"<(?:script|style|link|iframe|img|object|embed)\b|\s(?:style|on\w+)\s*=", re.I)


class Turn:
    """Who and where this turn is, from Hermes' session variables."""

    def __init__(self):
        from gateway.session_context import get_session_env
        self.chat = get_session_env("HERMES_SESSION_CHAT_ID", "")
        self.ids = [i for i in (get_session_env("HERMES_SESSION_USER_ID", ""),
                                get_session_env("HERMES_SESSION_USER_ID_ALT", "")) if i]
        self.message = get_session_env("HERMES_SESSION_MESSAGE_ID", "")
        self.name = get_session_env("HERMES_SESSION_USER_NAME", "")
        self.now = settings.now()

    def group(self) -> str:
        if not self.chat.endswith("@g.us"):
            raise GroupError("esto se usa desde un grupo.")
        return self.chat


def _person(conn, chat: str, who: str) -> tuple[str, str]:
    number = re.sub(r"\D", "", who)
    if len(number) >= 8:
        return number, who
    want = plain(who)
    rows = conn.execute("SELECT id, name FROM people WHERE chat = ? ORDER BY last_at DESC", (chat,)).fetchall()
    hit = [r for r in rows if want and want in plain(r["name"])]
    if not hit:
        raise GroupError(f"no sé quién es «{who}» en este grupo: todavía no le he visto escribir.")
    if len({r["id"] for r in hit}) > 1:
        raise GroupError(f"hay varios «{who}»: " + ", ".join(sorted({r['name'] for r in hit})) + ". ¿Cuál?")
    return hit[0]["id"], hit[0]["name"]


def _with_neighbors(conn, chat: str, hits: list) -> list[str]:
    found, blocks = {hit["id"] for hit in hits}, []
    for hit in hits:
        before, after = (conn.execute(
            f"SELECT * FROM messages WHERE chat = ? AND (at, id) {way} (?, ?) ORDER BY at {order}, id {order} LIMIT ?",
            (chat, hit["at"], hit["id"], NEIGHBORS)).fetchall() for way, order in (("<", "DESC"), (">", "ASC")))
        window = {row["id"]: row for row in (*before[::-1], hit, *after)}
        if blocks and blocks[-1].keys() & window.keys():
            blocks[-1].update(window)
        else:
            blocks.append(window)
    lines = []
    for block in blocks:
        lines += [*(["—"] if lines else []), *(f"» {line(row)}" if row["id"] in found else line(row, NEIGHBOR_SIZE)
                                               for row in block.values())]
    return lines


def group_history(args: dict, t: Turn) -> dict:
    chat = t.group()
    limit = max(1, min(int(args.get("limit") or 60), 300))
    where, params = ["m.chat = ?"], [chat]
    if args.get("days"):
        where.append("m.at >= ?")
        params.append(iso(t.now - timedelta(days=float(args["days"]))))
    if args.get("person"):
        where.append("(m.name LIKE ? OR m.sender = ?)")
        params += [f"%{args['person']}%", re.sub(r"\D", "", str(args["person"])) or "-"]
    cond = " AND ".join(where)
    with connect() as conn:
        if args.get("query"):
            words = [w for w in re.findall(r"\w+", plain(args["query"])) if len(w) > 1]
            if not words:
                raise GroupError("«query» necesita al menos una palabra.")
            found = f"FROM messages_fts f JOIN messages m ON m.id = f.rowid WHERE messages_fts MATCH ? AND {cond}"
            match = [" OR ".join(f'"{w}"*' for w in words), *params]
            count = conn.execute(f"SELECT COUNT(*) n {found}", match).fetchone()["n"]
            rows = conn.execute(f"SELECT m.* {found} ORDER BY m.at DESC, m.id DESC LIMIT ?", [*match, limit]).fetchall()
            return {"encontrados": count, "mensajes": _with_neighbors(conn, chat, rows[::-1])}
        total = conn.execute(f"SELECT COUNT(*) n, MIN(m.at) a, MAX(m.at) b FROM messages m WHERE {cond}", params).fetchone()
        people = conn.execute(f"SELECT COALESCE(NULLIF(m.name, ''), m.sender) who, COUNT(*) n, MAX(m.at) last "
                              f"FROM messages m WHERE {cond} AND m.source <> 'anton' GROUP BY who ORDER BY n DESC "
                              f"LIMIT 60", params).fetchall()
        rows = conn.execute(f"SELECT m.* FROM messages m WHERE {cond} ORDER BY m.at DESC LIMIT ?",
                            [*params, limit]).fetchall()
        admins(conn, chat, t.now)
        data = load(conn, chat)
        wrote = {i for r in conn.execute("SELECT id FROM people WHERE chat = ?", (chat,)) for i in aliases([r["id"]])}
    silent = sum(1 for p in data.get("participants") or [] if not set(p["ids"]) & wrote)
    return {"mensajes_total": total["n"], "desde": total["a"], "hasta": total["b"],
            "personas_en_el_grupo": len(data.get("participants") or []) or None,
            "never_wrote": silent if data.get("participants") else None,
            "quien_escribe": [{"persona": p["who"], "mensajes": p["n"], "ultimo": (p["last"] or "")[:10]} for p in people],
            "ultimos": [line(r) for r in reversed(rows)]}


def group_update(args: dict, t: Turn) -> dict:
    chat = t.group()
    changes = args.get("changes") or []
    if not isinstance(changes, list) or not changes:
        raise GroupError("«changes» es una lista de {kind, value}.")
    for c in changes:
        if not isinstance(c, dict) or c.get("kind") not in CHANGE_KINDS or not str(c.get("value") or "").strip():
            raise GroupError(f"cada cambio lleva «kind» ({', '.join(CHANGE_KINDS)}) y «value».")
    free = [c for c in changes if c["kind"] in FREE_KINDS]
    gated = [c for c in changes if c["kind"] not in FREE_KINDS]
    with connect() as conn:
        data = load(conn, chat)
        done = [apply(data, c, "Anton", t.now) for c in free]
        admin = is_admin(conn, chat, t.ids, t.now)
        if gated and admin:
            done += [apply(data, c, t.name or "un admin", t.now) for c in gated]
        save(conn, chat, data)
    if gated and not admin:
        who = t.name or "Alguien"
        question = f"{who} propone " + "; ".join(describe(c) for c in gated)
        send_poll(chat, f"¿Lo hago? {question}"[:255], ["✅ Sí, hazlo", "❌ No"],
                  {"kind": "decide", "who": "admins", "changes": gated, "proposer_name": who}, t.now)
        return {"hecho": done, "propuesta": question,
                "message": "No es admin: mandé una encuesta al grupo donde solo cuenta el voto de un admin. Dilo en "
                           "una línea, nombrando a los admins si los sabes."}
    return {"hecho": done, "message": "Guardado. Dilo en una línea."}


def group_ask(args: dict, t: Turn) -> dict:
    chat = t.group()
    options = [str(o).strip()[:100] for o in args.get("options") or [] if str(o).strip()]
    if not 2 <= len(options) <= MAX_OPTIONS or len(set(options)) != len(options):
        raise GroupError(f"una encuesta lleva de 2 a {MAX_OPTIONS} opciones distintas.")
    question = str(args.get("question") or "").strip()
    if not question:
        raise GroupError("falta «question».")
    kind = "tally" if args.get("kind") == "tally" else "decide"
    send_poll(chat, question, options, {"kind": kind, "who": "admins" if args.get("who") == "admins" else "anyone",
                                        "action": str(args.get("action") or "")[:500]}, t.now)
    return {"message": "Encuesta enviada. No repitas las opciones en tu mensaje."
                       + (" Cuando alguien decida, te llega como un turno nuevo." if kind == "decide" else "")}


PAGE_BUTTONS = {"calendar": "📅 Ver las fechas", "checklist": "✅ Ver la lista", "quiz": "✏️ Empezar el quiz",
                "table": "📊 Ver la tabla", "people": "👥 Ver quién es quién"}


def _button(wanted, page: dict) -> str:
    label = str(wanted or "").strip()
    if 0 < len(label) <= 20:
        return label
    return next((PAGE_BUTTONS[s["type"]] for s in page.get("s") or [] if s["type"] in PAGE_BUTTONS), "📄 Abrir la página")


def group_page(args: dict, t: Turn) -> dict:
    chat = t.group()
    if not settings.public_url():
        raise GroupError("no tengo dirección pública para mis páginas (ANTON_PUBLIC_URL): dilo por chat.")
    with connect() as conn:
        data = load(conn, chat)
        if args.get("kind") == "config":
            if not data["roles"]:
                raise GroupError("primero propone tus cargos con group_update role_propose.")
            admins(conn, chat, t.now)
            data = load(conn, chat)
            targets = [p["ids"] for p in data.get("participants") or [] if p.get("admin")] or [data.get("added_by") or []]
            targets = [ids for ids in targets if ids][:5]
            if not targets:
                raise GroupError("no sé quién es admin de este grupo.")
            boxes = []
            for ids in targets:
                person = min(ids, key=len)  # the phone number when Baileys gave both
                boxes.append((person, open_box(conn, chat, person, name_of(conn, chat, ids), t.now)))
        elif args.get("kind") not in games.GAMES:
            title = str(args.get("title") or "").strip()
            if not title:
                raise GroupError("falta «title».")
            page = {"k": "page", "g": data.get("name") or "", "c": data.get("color"), "t": title[:120],
                    "i": str(args.get("intro") or "")[:1000], "s": clean_sections(args.get("sections"))}
            target, label = chat, None
            if args.get("to"):
                person, label = _person(conn, chat, str(args["to"]))
                target = jid(person)
    try:
        if args.get("kind") in games.GAMES:
            send_game(chat, args["kind"], t.now, str(args.get("text") or "")[:1000], str(args.get("button") or "").strip())
            return {"message": "El juego ya está en el grupo como un botón. No repitas su contenido; di en una línea "
                               "qué trae."}
        if args.get("kind") == "config":
            sent = []
            for person, box in boxes:
                text = (f"Para «{data.get('name') or 'tu grupo'}»: aquí prendes o apagas mis cargos, agregas otros y "
                        "me corriges si entendí algo mal.")
                bridge.page(jid(person), text, "⚙️ Elegir mis cargos", page_url(config_page(data, box)))
                note_sent(jid(person), text, t.now)
                sent.append(person)
            return {"enviada_a": len(sent), "message": f"La página de cargos le llegó por privado a {len(sent)} "
                    "admin(s). Dilo en el grupo en una línea."}
        text = str(args.get("text") or title)[:1000]
        bridge.page(target, text, _button(args.get("button"), page), page_url(page))
    except bridge.BridgeError as exc:
        raise GroupError(f"WhatsApp no aceptó el mensaje ({exc}); inténtalo en un rato.") from None
    note_sent(target, f"{text} [página: {title}]", t.now)
    return {"message": (f"La página le llegó por privado a {label}. Dilo en una línea." if label else
                        "La página ya está en el grupo como un botón. No repitas su contenido; di en una línea qué trae.")}


def group_document(args: dict, t: Turn) -> dict:
    if not t.chat:
        raise GroupError("no sé en qué chat estoy.")
    title, sheets = str(args.get("title") or "").strip()[:120], str(args.get("sheets") or "").strip()
    if not title:
        raise GroupError("falta «title».")
    if not sheets.startswith("<section class=\"sheet") or not sheets.endswith("</section>"):
        raise GroupError("«sheets» son solo las hojas: de la primera <section class=\"sheet…\"> al último </section>.")
    if m := FOREIGN.search(sheets):
        raise GroupError(f"quita «{m[0].strip()}»: el diseño lo pongo yo y el archivo no usa nada de afuera.")
    design = (settings.PACKAGE / "soul" / "assets" / "document.html").read_text(encoding="utf-8")
    head = re.sub(r"<title>.*?</title>", lambda _: f"<title>{escape(title)}</title>", design.split("<body>")[0])
    name = (re.sub(r"[^\w -]", "", title).strip() or "Documento") + ".html"
    folder = settings.home() / "anton" / "documents" / f"{t.now:%Y%m%d-%H%M%S-%f}"
    folder.mkdir(parents=True)
    file = folder / name
    file.write_text(f"{head}<body>\n\n{sheets}\n\n</body>\n</html>\n", encoding="utf-8")
    text = str(args.get("text") or title)[:1000]
    try:
        bridge.document(t.chat, file, name, text)
    except bridge.BridgeError as exc:
        raise GroupError(f"WhatsApp no aceptó el archivo ({exc}); inténtalo en un rato.") from None
    note_sent(t.chat, f"{text} [documento: {title}]", t.now)
    return {"message": "El documento ya está en el chat como archivo. No repitas su contenido; di en una línea qué trae."}


def _shared_member(conn, ids: list[str], who: str) -> tuple[str, str, str]:
    chats = groups_of(conn, ids)
    number, want = re.sub(r"\D", "", who), plain(who)
    marks = ",".join("?" * len(chats))
    rows = conn.execute(f"SELECT id, name, chat FROM people WHERE chat IN ({marks}) ORDER BY last_at DESC",
                        chats).fetchall() if chats else []
    hit = {}
    for r in rows:
        if (len(number) >= 8 and r["id"] == number) or (len(number) < 8 and want and want in plain(r["name"])):
            hit.setdefault(r["id"], r)
    if not hit:
        raise GroupError(f"no encuentro a «{who}» en un grupo donde estemos tú y yo.")
    if len(hit) > 1:
        raise GroupError(f"hay varios «{who}»: " + ", ".join(sorted({r['name'] for r in hit.values()})) + ". ¿Cuál?")
    found = next(iter(hit.values()))
    return found["id"], found["name"], found["chat"]


def group_dm(args: dict, t: Turn) -> dict:
    text = str(args.get("text") or "").strip()
    if not text:
        raise GroupError("falta «text».")
    who = str(args.get("person") or "")
    with connect() as conn:
        if t.chat.endswith("@g.us"):
            person, name = _person(conn, t.chat, who)
            chat = t.chat
        else:
            person, name, chat = _shared_member(conn, t.ids, who)
        group_name = load(conn, chat).get("name") or "el grupo"
    from_group = chat == t.chat
    message = f"(Desde «{group_name}») {text}" if from_group else f"(De {t.name or 'alguien'}, de «{group_name}») {text}"
    try:
        bridge.send(jid(person), message)
    except bridge.BridgeError as exc:
        raise GroupError(f"WhatsApp no aceptó el mensaje ({exc}).") from None
    note_sent(jid(person), message, t.now)
    return {"message": f"Le escribí por privado a {name}. En el grupo di solo que ya le escribiste, sin cifras ni motivo."
            if from_group else f"Le escribí por privado a {name} de tu parte. Confírmalo en una línea."}


def group_relay(args: dict, t: Turn) -> dict:
    chat = t.group()
    target, text = plain(args.get("target") or ""), str(args.get("text") or "").strip()
    if not target or not text:
        raise GroupError("faltan «target» y «text».")
    with connect() as conn:
        options = {c: load(conn, c) for c in set(groups_of(conn, t.ids)) - {chat}}
        source = load(conn, chat)
    hits = [c for c, d in options.items() if target in plain(d.get("name") or "")]
    if not hits:
        names = [d.get("name") for d in options.values() if d.get("name")]
        raise GroupError("no estoy en un grupo con ese nombre donde también estés tú"
                         + (f". Los tuyos: {', '.join(names)}." if names else "."))
    if len(hits) > 1:
        raise GroupError("varios grupos se llaman así: " + ", ".join(options[c].get("name") for c in hits))
    message = f"📣 Aviso desde «{source.get('name') or 'otro grupo'}», de {t.name or 'alguien'}:\n{text}"
    try:
        bridge.send(hits[0], message)
    except bridge.BridgeError as exc:
        raise GroupError(f"WhatsApp no aceptó el aviso ({exc}).") from None
    note_sent(hits[0], message, t.now)
    return {"message": f"Aviso enviado a «{options[hits[0]].get('name')}». Confírmalo en una línea."}


def group_remind(args: dict, t: Turn) -> dict:
    chat = t.chat
    if not chat:
        raise GroupError("no sé en qué chat estoy.")
    tz = settings.tz()
    with connect() as conn:
        if args.get("action") == "remove":
            if not conn.execute("DELETE FROM reminders WHERE id = ? AND chat = ?",
                                (int(args.get("reminder_id") or 0), chat)).rowcount:
                raise GroupError("no hay un recordatorio pendiente con ese id.")
            done = "Borrado"
        else:
            text = str(args.get("text") or "").strip()
            if not text:
                raise GroupError("falta «text».")
            moments = []
            for v in args.get("at") or []:
                try:
                    at = datetime.fromisoformat(str(v).strip().replace(" ", "T"))
                except ValueError:
                    raise GroupError(f"«{v}» no es una fecha YYYY-MM-DD HH:MM.") from None
                at = at if at.tzinfo else at.replace(tzinfo=tz)
                if at <= t.now:
                    raise GroupError(f"«{v}» ya pasó.")
                moments.append(at)
            if not moments:
                raise GroupError("falta «at»: una lista de fechas y horas.")
            for at in moments:
                conn.execute("INSERT INTO reminders(chat, text, at, by) VALUES (?, ?, ?, ?)",
                             (chat, text[:1000], iso(at), t.name))
            done = "Programado para el " + " y el ".join(human(at, tz) for at in moments)
        pending = [{"id": r["id"], "cuando": human(datetime.fromisoformat(r["at"]), tz), "texto": r["text"]}
                   for r in conn.execute("SELECT * FROM reminders WHERE chat = ? ORDER BY at", (chat,))]
    return {"pendientes": pending, "message": done + ". Dilo así."}


def group_admin(args: dict, t: Turn) -> dict:
    return moderation.ask(args, t.group(), t.ids, t.message, t.now)


def my_groups(args: dict, t: Turn) -> dict:
    return mine(t.ids, t.now)


def agent_link(args: dict, t: Turn) -> dict:
    if args.get("action") == "unlink":
        return {"message": "Desvinculado: le quité el acceso a su T3 Code. Dilo en una línea." if agent.unlink(t.ids)
                else "No tenía un T3 Code vinculado. Dilo en una línea."}
    agent.link(t.ids, t.chat, str(args.get("address") or ""))
    return {"message": "Le mandé por privado el enlace para aprobar a Anton en su T3 Code. Dilo en una línea." + (
        " Apenas lo apruebe, se lanza solo lo que te pidió." if agent.asked(agent.person_of(t.ids)) else "")}


def agent_thread(args: dict, t: Turn) -> dict:
    order = dict(args)
    if str(order.get("action") or "new") == "new" and t.chat.endswith("@g.us"):
        defaults = project_channel.defaults(t.chat)
        if defaults:
            if not str(order.get("project") or "").strip() and defaults.get("t3_project"):
                order["project"] = defaults["t3_project"]
            if not str(order.get("repo") or "").strip() and len(defaults.get("repos") or []) == 1:
                order["repo"] = defaults["repos"][0]
    return agent.thread(t.ids, t.chat, t.name, t.message, order)


def x_watch(args: dict, t: Turn) -> dict:
    if not t.chat:
        raise GroupError("no sé en qué chat estoy.")
    if args.get("action") == "remove":
        done = watch.remove(t.chat, int(args.get("watch_id") or 0))
        return {**done, "message": "Dejé de vigilar esa cuenta. Dilo en una línea."}
    if args.get("action") == "list":
        return watch.listed(t.chat)
    if args.get("action") == "check":
        return {**watch.look(t.chat, str(args.get("account") or ""), float(args.get("days") or 0), t.now),
                "message": "Esto es lo que dice X ahora mismo. «total» ya está contado: di ese número, no cuentes tú."}
    done = watch.add(t.chat, t.name, str(args.get("account") or ""), str(args.get("about") or ""), t.now)
    return {**done, "message": "Vigilando: reviso sus posts cada minuto y aviso aquí cuando publique eso. Dilo en una "
                               "línea." if done["x_responde"] else "Quedó guardado, pero X no responde ahora mismo: "
                               "empiezo a vigilar apenas responda. Dilo en una línea."}


def github(args: dict, t: Turn) -> dict:
    if not args.get("link"):
        return about(t.chat, t.ids)
    return read(str(args.get("link") or ""), str(args.get("path") or ""), int(args.get("page") or 1), t.chat, t.ids, t.name)


def finance(args: dict, t: Turn) -> dict:
    if not t.chat.endswith("@g.us"):
        return {"respuesta": NOT_HERE, "nota": "Dilo así."}
    return answer(t.chat, args, t.ids, t.name, t.now, t.message)


def group_fund(args: dict, t: Turn) -> dict:
    return fund.answer(t.group(), args, t.ids, t.name, t.now, t.message)


def project(args: dict, t: Turn) -> dict:
    return project_channel.answer(t.group(), args, t.ids, t.name, t.now)


TEXT = {"type": "string"}
TOOLS = [
    (group_history, "Lee el historial de este grupo (el chat exportado o compartido, y todo lo que se dijo desde que "
     "estás aquí, aunque no te hablaran). Sin «query»: estadísticas (cuántos mensajes, quién escribe cuánto, de qué fecha "
     "a qué fecha) y los últimos mensajes. Con «query»: los mensajes que lo mencionan (marcados con »), con fecha y autor, "
     "y los que se dijeron justo antes y después de cada uno, porque la respuesta suele venir en el siguiente; «encontrados» "
     "cuenta solo los que lo mencionan. «person» filtra "
     "por quien escribió; «days» mira solo los últimos días.",
     {"query": TEXT, "person": TEXT, "days": {"type": "number"}, "limit": {"type": "integer"}}, []),
    (group_update, "Cambia lo que eres en este grupo. «changes» es una lista de {kind, value, note?}: brain (lo que "
     "entendiste del grupo, en texto: qué es, quién es quién, qué se repite, qué falta; lo reemplaza entero), "
     "role_propose (un cargo que propones; no se activa solo), role_on / role_off / role_add (activar, apagar o agregar "
     "un cargo), goal_add / goal_done (una meta del grupo), correction (algo que entendiste mal), mode (yolo o normal), "
     "color (#RRGGBB de tus páginas). brain y role_propose los guardas tú cuando quieras; lo demás lo aplica un admin: "
     "si lo pide alguien que no es admin, sale una encuesta donde solo cuenta el voto de un admin.",
     {"changes": {"type": "array", "items": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": list(CHANGE_KINDS)}, "value": TEXT, "note": TEXT},
         "required": ["kind", "value"]}}}, ["changes"]),
    (group_ask, "Pregunta algo al grupo con una encuesta de WhatsApp (votar es responder). kind «decide»: el primer "
     "voto que cuenta lo decide y te llega como un turno nuevo; pon en «action» qué harás si dicen que sí. kind "
     "«tally»: una votación abierta (una fecha, un lugar) que solo cuenta votos; ves el conteo en tu contexto. «who»: "
     "anyone o admins (solo cuenta el voto de un admin).",
     {"question": TEXT, "options": {"type": "array", "items": TEXT}, "kind": {"type": "string", "enum": ["decide", "tally"]},
      "who": {"type": "string", "enum": ["anyone", "admins"]}, "action": TEXT}, ["question", "options"]),
    (group_page, "Manda una página que se abre dentro de WhatsApp, con el diseño de Anton y el color del grupo. kind "
     "«config»: la página donde un admin prende o apaga tus cargos, agrega otros, corrige lo que entendiste y elige el "
     "modo y el color; le llega por privado a cada admin. kind «page»: una página que armas tú (un calendario, una lista, "
     "un simulacro, una tabla, quién hace qué) con «title», «intro», «text» (el mensaje sobre el botón), «button» (hasta 20 letras) y "
     "«sections»: cada una {type, title, items}. type list: items [{text, detail?}]; calendar: [{date YYYY-MM-DD, "
     "time?, text, detail?}]; checklist: [{text, who?, done?}]; quiz: [{question, options[2-6], answer (índice), why?}]; "
     "table: {columns[], rows[[]]}; text: {text}; people: [{name, note}]. «to»: alguien del grupo para mandársela por "
     "privado. Los juegos listos no llevan nada más, cada uno con lo de este grupo: kind «games» (el menú con todos, cuando "
     "no dicen cuál), «dino» (el dinosaurio que salta cactus), «older» (¿Qué fue primero?: toca lo más antiguo), «rather» "
     "(¿Qué prefieres?: dos opciones y qué eligió cada quien) y «rather_spicy» (lo mismo con preguntas lámparas, de "
     "doble sentido): esa solo cuando la piden con esas palabras, nunca la propones tú.",
     {"kind": {"type": "string", "enum": ["config", "page", *games.GAMES]}, "title": TEXT, "intro": TEXT, "text": TEXT,
      "button": TEXT, "to": TEXT, "sections": {"type": "array", "items": {"type": "object"}}}, ["kind"]),
    (group_document, "Manda a este chat un documento para imprimir (una crónica, un informe, un certificado) como archivo "
     "HTML en hojas A4. Antes lee sus piezas con skill_view name=anton file_path=assets/document.html. «sheets»: solo las "
     "hojas, de la primera <section class=\"sheet…\"> al último </section>, con esas piezas; el diseño lo pongo yo. "
     "«text»: el mensaje que acompaña al archivo.", {"title": TEXT, "sheets": TEXT, "text": TEXT}, ["title", "sheets"]),
    (group_dm, "Escríbele por privado a alguien del grupo (lo delicado nunca va al grupo: notas, deudas, salud, algo "
     "personal). Desde un chat privado, a alguien de un grupo donde estás con quien te escribe, de su parte. "
     "«person»: su nombre como aparece en el grupo, o su número. «text»: solo el mensaje; de qué grupo y de parte de "
     "quién viene lo pongo yo, siempre: no hay privados anónimos.", {"person": TEXT, "text": TEXT},
     ["person", "text"]),
    (group_relay, "Pasa un aviso a otro grupo donde también estás y donde también está quien te lo pide. «target»: el "
     "nombre de ese grupo.", {"target": TEXT, "text": TEXT}, ["target", "text"]),
    (group_remind, "Un aviso a una hora exacta en este chat (un grupo o un chat privado), sin el modelo: «at» es una "
     "lista de fechas y horas locales "
     "YYYY-MM-DD HH:MM y «text» lo que dirá. action remove con «reminder_id» lo borra.",
     {"action": {"type": "string", "enum": ["add", "remove"]}, "text": TEXT, "at": {"type": "array", "items": TEXT},
      "reminder_id": {"type": "integer"}}, []),
    (group_admin, "Pide hacer algo que solo hace un admin de WhatsApp en este grupo. Tú nunca lo haces directo, ni en modo "
     "yolo: sale una encuesta que dice exactamente qué va a pasar, y solo si confirma quien lo pidió (o un admin, si quien lo pidió "
     "no lo es) se hace; caduca en 10 minutos. Úsala solo cuando alguien te lo acaba de pedir. «action»: delete_message (borrar un "
     "mensaje para todos: el mensaje al que respondió quien te escribe; si no respondió a ninguno, «message» con palabras de ese "
     "mensaje y «person» si dice de quién es; «message_id» solo con un id que te dio esta herramienta), remove_person / "
     "make_admin / remove_admin («person»: su nombre en el grupo; vacío es quien escribió el mensaje respondido), add_person "
     "(«person»: su número con código de país), rename_group / describe_group («text»: el nombre o la descripción completa). "
     "Un mensaje, una persona o un cambio por llamada.",
     {"action": {"type": "string", "enum": list(moderation.ACTIONS)}, "message": TEXT, "message_id": {"type": "integer"},
      "person": TEXT, "text": TEXT}, ["action"]),
    (my_groups, "Lo de esta persona en todos los grupos donde está con Anton: qué es cada grupo, tus cargos, metas, "
     "encuestas abiertas, recordatorios, lo último que se dijo y lo que le escribiste por privado. Úsalo en su chat "
     "privado cuando pregunte por sus grupos o «qué tengo».", {}, []),
    (agent_link, "Vincula el T3 Code de quien te escribe (su agente de programación: Claude Code o Codex en su "
     "computadora) para lanzarle hilos. «address»: la dirección de su T3 Code (https://….t3coderelay.com), escrita como "
     "sea; sin ella usa la que ya conoces de esa persona. Le llega por privado un enlace para aprobarte, y al aprobarlo "
     "se lanza solo lo que te haya pedido. action unlink lo desvincula.",
     {"address": TEXT, "action": {"type": "string", "enum": ["link", "unlink"]}}, []),
    (agent_thread, "Los hilos de T3 Code (Claude Code o Codex trabajando en la compu de alguien) de este chat: son del "
     "grupo, y los continúa cualquiera con permiso, los haya pedido quien los haya pedido. Mira la lista de hilos de tu "
     "contexto antes de elegir. action continue: algo más sobre lo que hizo o está haciendo un hilo («mergéalo», "
     "«retómalo», «cámbiale el color», la respuesta a lo que preguntó); va a ese hilo, que ya sabe de qué se trata. "
     "action after: algo que hacer cuando ese hilo termine; queda guardado y se le pasa solo. action read: todo lo que "
     "entregó un hilo, si piden el detalle. action new: un trabajo que ningún hilo de la lista tiene entre manos, o si "
     "piden otro hilo. «thread»: el número del hilo en la lista (continue, after y read). «request»: el encargo "
     "completo, con lo del grupo que el agente necesita saber (él no ve el chat). «title», para new: de qué va, en 3 a "
     "6 palabras. «project», para new: el nombre de un proyecto de su T3 Code si lo nombra; sin él, el hilo trabaja en "
     "una carpeta nueva. «repo», para new: el repo de GitHub que de verdad hay que tocar, dueño/repo; si es algo nuevo "
     "para una organización, organización/nombre. Cuando el hilo termina, pregunta o se cae, el aviso llega solo a su chat. Si ninguna compu "
     "está vinculada o responde, el encargo queda guardado y sale solo cuando se pueda.",
     {"action": {"type": "string", "enum": ["new", "continue", "after", "read"]}, "thread": {"type": "integer"},
      "request": TEXT, "title": TEXT, "project": TEXT, "repo": TEXT}, ["action"]),
    (x_watch, "Vigila una cuenta de X (Twitter) y avisa en este chat cuando publique algo sobre lo que te pidieron: "
     "cada post nuevo te llega como un turno y tú decides si es eso. «account»: su @ o el enlace de su perfil. "
     "«about»: de qué avisar, con las palabras de quien lo pide (por ejemplo «cuando anuncie un reset de los límites "
     "de Codex»). action check: lee la cuenta en este momento; úsala siempre que pregunten por lo último "
     "de una cuenta que vigilas, si ya hubo reset o cuántos van, en vez de contestar con lo que se dijo antes («days»: solo los últimos días). "
     "action list muestra lo que vigilas aquí; remove con «watch_id» deja de vigilar.",
     {"action": {"type": "string", "enum": ["add", "check", "list", "remove"]}, "account": TEXT, "about": TEXT,
      "days": {"type": "number"},
      "watch_id": {"type": "integer"}}, []),
    (github, "Lee GitHub con tu propia cuenta, también los repos privados donde te invitaron. Solo lee: no comenta ni "
     "cambia nada. «link»: el enlace de un repo (o dueño/repo: descripción, PRs e issues abiertos, los últimos PRs fusionados y la lista de archivos), "
     "de un archivo o carpeta, de un PR (descripción, comentarios y diff), de un issue o de un commit. «path»: un "
     "archivo o carpeta del repo, en la versión del enlace; con el enlace de un PR lees el archivo entero como queda en "
     "ese PR. Lo largo viene en páginas: pide la siguiente con «page». Si no puedes entrar, guarda el pedido, te dice a "
     "qué cuenta invitar y lo retoma aquí cuando te inviten. Sin «link»: cuál es tu cuenta y qué repos lees aquí, por si nombran un proyecto sin dar el enlace.",
     {"link": TEXT, "path": TEXT, "page": {"type": "integer"}}, []),
    (finance, "Las finanzas de una persona, en un grupo donde solo están ella y tú. Las lees de los avisos de su banco, y "
     "anotas lo que te cuente que gastó. action note_spend: gastó «amount» en «what», con su «category» («gasté 4.6 en el sweet», «3 de taxi en "
     "efectivo»); «paid» solo si dijo cómo pagó, «days_ago» si no fue hoy, y una llamada por cada gasto; undo_spend: borrar un gasto que te "
     "contó («what» o «amount»; sin nada, el último); para corregirlo, undo_spend y otra vez note_spend; start: empezar aquí («lleva mis finanzas»); status: cómo va, si llega a fin de mes; spent: "
     "cuánto gastó en «period» y, si lo pide, en «what» (una categoría, un comercio o una persona a la que le pasa plata); "
     "received: cuánto le entró en «period» y, si lo pide, de quién («what»); moves: sus últimos movimientos, o los de «what»; "
     "fixed: sus pagos fijos y suscripciones; afford: si le alcanza para algo de "
     "«amount» dólares; owed: quién le debe; paid: ya le pagaron «what», una compra dividida; balance: cuánto tiene; con «amount» "
     "(en el banco) o «cash» (en efectivo), te dijo cuánto tiene; not_mine: lo que le llega de «what» no es suyo, solo pasa por su cuenta; "
     "mine: sí es suyo; category, not_mine y mine con «amount», o con «min» y «max», valen solo para los movimientos de «what» de ese monto "
     "(«los 25 que le paso a Ana son comida»); forget_rule: borrar una de esas reglas; delete_move: un movimiento está mal, también si llegó de su "
     "banco («ese está mal», «borra el de 30000»), con «what» o «amount»; sin nada, el que le acabas de señalar o el último; restore_move: "
     "traerlo de vuelta; confirm_move: un movimiento por confirmar sí es suyo; forecast: de dónde sale si llega a fin de mes, con cada cifra; "
     "hide_forecast / show_forecast: ya no quiere ver el pronóstico, o lo quiere de vuelta; payday: cuándo cobra, con «date» (el próximo día "
     "de cobro) o «days» (los días del mes); sin nada, vuelves a calcularlo; rename: llamar a «what» de otra forma («name»: «Mamá»); category: mover «what» (un comercio o una persona) a «category»; not_fixed / not_split: «what» "
     "no es pago fijo o no se dividió; ideas: te pide una idea para su plata; accept / dismiss: dice que sí o que no a la "
     "idea que le propusiste; goal: quiere guardar «amount» hasta su próximo sueldo, o hasta «date»; limit: tope de «amount» en «what» este mes, o hasta «date»; "
     "drop: quiere dejar la suscripción «what»; plans: cómo va lo acordado; quit: ya no quiere seguir «what»; open: mandar su página "
     "con gráficos; connect: volver a conectar los correos; stop: borrar todo, solo si lo pide claramente.",
     {"action": {"type": "string", "enum": ["note_spend", "undo_spend", "status", "spent", "received", "moves", "fixed", "afford", "owed", "paid",
                                            "balance", "category", "not_fixed", "not_split", "not_mine", "mine",
                                            "rename", "forget_rule", "delete_move", "restore_move", "confirm_move", "forecast",
                                            "hide_forecast", "show_forecast", "payday", "ideas", "accept", "dismiss", "goal", "limit", "drop", "plans",
                                            "quit", "open", "connect", "start", "stop"]},
      "period": {"type": "string", "enum": ["today", "yesterday", "week", "last_week", "month", "last_month", *MONTHS]},
      "what": TEXT, "category": {"type": "string", "enum": CATEGORIES}, "amount": {"type": "number"},
      "cash": {"type": "number"}, "paid": {"type": "string", "enum": ["cash", "bank"]}, "days_ago": {"type": "integer"},
      "name": TEXT, "min": {"type": "number"}, "max": {"type": "number"}, "date": {"type": "string", "description": "YYYY-MM-DD"},
      "days": {"type": "array", "items": {"type": "integer"}}},
     ["action"]),
    (group_fund, "El fondo de este grupo: cuotas mensuales, pagos, gastos y saldo, llevados en un libro exacto. Todo número del "
     "fondo sale de aquí: nunca lo sumes ni lo saques del chat. action status: saldo, quién debe, pagos por confirmar y últimos "
     "gastos; history: los últimos movimientos, quién los anotó y cómo quedaron; page: la página con todo (lo que debe alguien le "
     "llega por privado si las deudas no se ven en el grupo). pay: alguien dice que pagó o manda el comprobante; «month» (YYYY-MM) "
     "es obligatorio y, si no lo dijo, pregúntaselo; «person» solo si paga por otra persona; «amount» solo si dijo cuánto. Queda por "
     "confirmar, o confirmado si lo dice el tesorero. Solo el tesorero, que no tiene que ser admin y no necesita encuesta: confirm / "
     "reject (un pago por confirmar: «entry_id», o «person» y «month»), spend (un gasto: «amount» y «note»), adjust (corregir: "
     "«amount» con signo y «note»; sin «person» suma o resta al saldo, con «person» cambia lo que debe: positivo debe más), undo "
     "(anula «entry_id», o lo último que hizo). configure, solo el tesorero o el capitán: «treasurer», «monthly_fee», «next_fee» con "
     "«next_fee_from» (YYYY-MM) si la cuota cambia más adelante, «due_day», «members» (suma gente; cada uno su nombre, o nombre y "
     "número si nunca ha escrito), «remove_members», «public_debts» (true: las deudas se ven en el grupo; false: por privado), "
     "«start_month» (desde qué mes paga la gente que sumas), «opening_balance» y «opening_debts» [{person, amount, month?}] con lo "
     "que el tesorero confirmó, nunca con lo que tú calculaste, «enabled». Montos en dólares.",
     {"action": {"type": "string", "enum": list(fund.ACTIONS)}, "person": TEXT, "month": TEXT, "amount": {"type": "number"},
      "note": TEXT, "entry_id": {"type": "integer"}, "limit": {"type": "integer"}, "treasurer": TEXT,
      "monthly_fee": {"type": "number"}, "next_fee": {"type": "number"}, "next_fee_from": TEXT, "due_day": {"type": "integer"},
      "members": {"type": "array", "items": TEXT}, "remove_members": {"type": "array", "items": TEXT},
      "public_debts": {"type": "boolean"}, "start_month": TEXT, "opening_balance": {"type": "number"},
      "opening_debts": {"type": "array", "items": {"type": "object", "properties": {
          "person": TEXT, "amount": {"type": "number"}, "month": TEXT}, "required": ["person", "amount"]}},
      "enabled": {"type": "boolean"}}, ["action"]),
    (project, "Configura este grupo como canal de proyecto (solo el capitán puede cambiarlo; cualquiera del grupo "
     "puede ver action status). action enable: prende el modo proyecto y fija enfoque, repos de GitHub (0, 1 o varios "
     "en «repos» o «add_repos»), proyecto de T3 Code por defecto («t3_project»), enlaces fijados («links»), notas "
     "(«notes») y si respondes sin @Anton («always_reply», por defecto true al prenderlo). action update: actualiza "
     "esos campos (también «remove_repos», «add_links», «remove_links», «add_notes», «remove_notes»). action disable: "
     "apaga el modo proyecto. action schedule_add: programa un seguimiento recurrente en este grupo con «schedule_kind» "
     "(daily, weekdays, days o interval), «time» (HH:MM local), «days» (días para days), «every_hours» (horas para "
     "interval), «schedule_focus» (qué revisar) y «quiet_if_nothing» (true para callar con [SILENT] si no hay "
     "novedades). action schedule_remove con «schedule_id» borra uno.",
     {"action": {"type": "string", "enum": ["status", "enable", "update", "disable", "schedule_add", "schedule_remove"]},
      "name": TEXT, "focus": TEXT, "repos": {"type": "array", "items": TEXT},
      "add_repos": {"type": "array", "items": TEXT}, "remove_repos": {"type": "array", "items": TEXT},
      "t3_project": TEXT, "links": {"type": "array", "items": TEXT}, "add_links": {"type": "array", "items": TEXT},
      "remove_links": {"type": "array", "items": TEXT}, "notes": {"type": "array", "items": TEXT},
      "add_notes": {"type": "array", "items": TEXT}, "remove_notes": {"type": "array", "items": TEXT},
      "always_reply": {"type": "boolean"},
      "schedule_kind": {"type": "string", "enum": list(project_channel.SCHEDULE_KINDS)},
      "time": TEXT, "days": {"type": "array", "items": TEXT}, "every_hours": {"type": "number"},
      "schedule_focus": TEXT, "quiet_if_nothing": {"type": "boolean"}, "schedule_id": {"type": "integer"}},
     ["action"]),
]


def register(ctx) -> None:
    for fn, description, properties, required in TOOLS:
        schema = {"name": fn.__name__, "description": description,
                  "parameters": {"type": "object", "properties": properties, **({"required": required} if required else {})}}
        ctx.register_tool(name=fn.__name__, toolset="anton", schema=schema, handler=_handler(fn))


def _handler(fn):
    def handle(args, **_):
        try:
            result = fn(dict(args or {}), Turn())
        except (GroupError, moderation.ModerationError) as exc:
            result = {"error": str(exc)}
        except Exception as exc:  # the model reads it and tells the group, instead of a stuck turn
            log.exception("herramienta %s", fn.__name__)
            result = {"error": f"falló por dentro ({exc.__class__.__name__})."}
        return json.dumps(result, ensure_ascii=False, default=str)
    return handle
