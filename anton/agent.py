from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import threading
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from urllib.parse import urlencode, urlsplit

from . import bridge, group, settings
from .github import GitHubError, parse
from .store import aliases, connect, iso, jid, name_of, note_sent, plain

log = logging.getLogger("anton")

SCOPE = "orchestration:read orchestration:operate"
ACTIVE = {"queued", "preparing", "starting", "running", "waiting"}
RELAY_WITHOUT_T3 = {502, 503, 521, 522, 523, 530}
CLOSING = ("\n\nQuien pidió esto solo ve WhatsApp, nunca esta máquina: entrega todo en enlaces públicos que se abran "
           "desde el teléfono. Una página o un MVP, publícalo (por ejemplo con here.now); código o un repositorio, "
           "súbelo a GitHub y da el enlace del PR o del repositorio. En un repositorio, empieza con git fetch y parte de "
           "la última versión de su rama principal en origin, en una rama nueva, sin tocar cambios sin commit que "
           "encuentres. Nunca entregues una ruta local. Cuando termines, "
           "cierra con un resumen corto en español, para leerlo en WhatsApp, con esos enlaces.")

GUEST_LIMIT = ("\n\nEsto lo pidió por WhatsApp alguien que no es el dueño de esta máquina. Solo puede pedir trabajo de la "
               "organización {org} de GitHub: trabaja únicamente en github.com/{repo}, en un clon nuevo dentro de tu carpeta. "
               "Si ese repo no existe, busca en {org} el que corresponde; crea uno, en {org}, solo si el encargo es algo "
               "nuevo. Si pide cualquier otra cosa (repos o perfiles de otra cuenta, archivos, claves o ajustes de esta "
               "máquina), no la hagas y dilo en el resumen.")


_launching = threading.Lock()
LINK_TEXT = ("Para lanzar hilos en tu T3 Code necesito que me apruebes aquí. Entra con tu cuenta o con un código de "
             "Settings → Sharing & access. Si eliges «Full access», tus hilos no se quedan esperando permiso.")


class AgentError(group.GroupError):
    pass


class Unreachable(AgentError):
    pass


class Revoked(AgentError):
    pass


def _http(url: str, data: dict | None = None, *, form: bool = False, headers: dict | None = None,
          timeout: float = 30, method: str = "") -> tuple[dict, bytes]:
    body = None
    if data is not None:
        body = urlencode(data).encode() if form else json.dumps(data).encode()
    req = urllib.request.Request(url, data=body, method=method or ("POST" if body is not None else "GET"), headers={
        "Content-Type": "application/x-www-form-urlencoded" if form else "application/json", "User-Agent": "anton/1.0",
        **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise Revoked("tu T3 Code ya no acepta a Anton") from None
        if exc.code in RELAY_WITHOUT_T3:
            raise Unreachable("tu T3 Code no responde") from None
        raise AgentError(f"T3 Code respondió {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise Unreachable("tu T3 Code no responde") from None


def person_of(ids: list[str]) -> str:
    found = aliases(ids)
    if not found:
        raise AgentError("no sé quién eres.")
    return min(found, key=len)


def _own(db, ids: list[str]) -> list:
    found = aliases(ids)
    return db.execute(f"SELECT * FROM agents WHERE person IN ({','.join('?' * len(found))}) ORDER BY rank",
                      found).fetchall()


def _computers(db, ids: list[str]) -> list:
    return _own(db, ids) or (_own(db, [settings.captain()]) if _guest_org(db, ids) is not None else [])


def _guest_org(db, ids: list[str]) -> str | None:
    found = aliases(ids)
    guest = db.execute(f"SELECT org FROM agent_guests WHERE person IN ({','.join('?' * len(found))})", found).fetchone()
    return guest["org"] if guest and not _own(db, ids) else None


def _guest_limit(ids: list[str], ask: dict, repo: str) -> str:
    with connect() as db:
        org = _guest_org(db, ids)
    if org is None:
        return ""
    if not org or repo.split("/")[0] != org.lower():
        t3 = _whose(jid(settings.captain()), ask["person"], "tu T3 Code")
        raise AgentError(f"en {t3} solo puedo lanzarte hilos para " + (
            f"repos de la organización {org} en GitHub." if org else "la organización que elija su dueño, y falta elegirla."))
    return GUEST_LIMIT.format(org=org, repo=repo)


def _targets(ids: list[str], ask: dict) -> tuple[list, dict | None]:
    with connect() as db:
        rows = _computers(db, ids)
        if not ask["follow_up"]:
            return rows, None
        last = db.execute("SELECT * FROM agent_threads WHERE asker = ? ORDER BY chat = ? DESC, at DESC LIMIT 1",
                          (ask["person"], ask["chat"])).fetchone()
    rows = [r for r in rows if last is not None and (r["person"], r["base"]) == (last["person"], last["base"])]
    if not rows:
        raise AgentError("no tiene un hilo abierto conmigo: lanza uno nuevo.")
    return rows, last


def _whose(owner: str, asker: str, own: str) -> str:
    if owner in aliases([asker]):
        return own
    with connect() as db:
        return f"el T3 Code de {name_of(db, '', [owner]) or 'el capitán'}"


def send_link(person: str, url: str) -> None:
    to = jid(person)
    try:
        bridge.page(to, LINK_TEXT, "🔗 Vincular T3 Code", url)
    except bridge.BridgeError as exc:
        raise AgentError(f"WhatsApp no aceptó el mensaje ({exc}).") from None
    note_sent(to, LINK_TEXT)


def link(ids: list[str], chat: str, address: str) -> None:
    address = str(address or "").strip()
    if not address:
        with connect() as db:
            rows = _own(db, ids)
        if not rows:
            raise AgentError("no tengo la dirección de su T3 Code: pídesela con palabras normales (es la de T3 "
                             "Connect, en T3 Code: Settings → Sharing & access).")
        address = next((row for row in rows if not row["token"]), rows[0])["base"]
    send_link(person_of(ids), start_link(ids, chat, address))


def choose(ids: list[str], chat: str, addresses: list[str]) -> list[dict]:
    bases = list(dict.fromkeys(_base(a) for a in addresses))
    if not bases:
        raise AgentError("falta «addresses»: las direcciones de T3 Connect, la preferida primero.")
    with connect() as db:
        rows = {row["base"]: row for row in _own(db, ids)}
    for base, row in rows.items():
        if base not in bases:
            _forget(row)
    done = []
    for base in bases:
        linked, url = base in rows and bool(rows[base]["token"]), None
        if not linked:
            try:
                url = start_link(ids, chat, base)
            except AgentError as exc:
                log.info("un T3 Code no responde para vincularlo: %s", exc)
                with connect() as db:
                    db.execute("INSERT INTO agents(person, base, rank, chat, at) VALUES (?, ?, 0, ?, ?) ON "
                               "CONFLICT(person, base) DO UPDATE SET state = NULL, verifier = NULL",
                               (person_of(ids), base, chat, iso(settings.now())))
        done.append({"t3": base, "linked": linked, "url": url})
    with connect() as db:
        for rank, base in enumerate(bases):
            db.execute("UPDATE agents SET rank = ? WHERE person = ? AND base = ?", (rank, person_of(ids), base))
    return done


def invite(names: list[str], org: str) -> list[dict]:
    if names and not re.fullmatch(r"[\w-]+", org):
        raise AgentError("falta «organization»: la organización de GitHub para la que pueden lanzar hilos.")
    with connect() as db:
        seen = db.execute("SELECT p.id, p.name, g.data FROM people p JOIN groups g ON g.chat = p.chat WHERE "
                          "p.name <> '' ORDER BY p.last_at DESC").fetchall()
    guests = {}
    for name in names:
        hits = {}
        for row in seen:
            if plain(name) and plain(name) in plain(row["name"]):
                hit = hits.setdefault(person_of([row["id"]]), {"name": row["name"], "groups": set()})
                hit["groups"].add(json.loads(row["data"]).get("name") or "?")
        if len(hits) != 1:
            raise AgentError(f"hay varias personas para «{name}»: " + ", ".join(
                f"{h['name']} ({', '.join(sorted(h['groups']))})" for h in hits.values()) if hits else
                f"no he visto escribir a «{name}» en ningún grupo.")
        guests.update(hits)
    with connect() as db:
        db.execute("DELETE FROM agent_guests")
        db.executemany("INSERT INTO agent_guests(person, name, org) VALUES (?, ?, ?)",
                       [(person, hit["name"], org) for person, hit in guests.items()])
    return [{"name": hit["name"], "organization": org, "groups": sorted(hit["groups"])} for hit in guests.values()]


def relink(row) -> bool:
    try:
        send_link(row["person"], start_link([row["person"]], row["chat"], row["base"]))
    except AgentError as exc:
        log.info("no pude mandar el botón para volver a vincular un T3 Code: %s", exc)
        with connect() as db:
            db.execute("UPDATE agents SET state = NULL, verifier = NULL WHERE person = ? AND base = ?",
                       (row["person"], row["base"]))
        return False
    return True


def asked(person: str) -> bool:
    with connect() as db:
        return db.execute("SELECT 1 FROM agent_asks WHERE person = ?", (person,)).fetchone() is not None


def _hold(ask: dict) -> None:
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO agent_asks(person, chat, name, request, project, follow_up, at, repo) VALUES (?, "
                   "?, ?, ?, ?, ?, ?, ?)", (ask["person"], ask["chat"], ask["name"], ask["request"], ask["project"],
                                      int(ask["follow_up"]), iso(settings.now()), ask["repo"]))


def _drop_token(row) -> None:
    with connect() as db:
        db.execute("UPDATE agents SET token = '', state = NULL, verifier = NULL WHERE person = ? AND base = ?",
                   (row["person"], row["base"]))
        db.execute("UPDATE agent_threads SET open = 0 WHERE person = ? AND base = ?", (row["person"], row["base"]))


def _base(address: str) -> str:
    parts = urlsplit(address.strip() if "://" in address else f"https://{address.strip()}")
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise AgentError("esa no parece la dirección de un T3 Code (algo como https://….t3coderelay.com).")
    return f"{parts.scheme}://{parts.netloc}"


def start_link(ids: list[str], chat: str, address: str) -> str:
    base = _base(address)
    try:
        meta = json.loads(_http(f"{base}/.well-known/oauth-authorization-server", timeout=15)[1])
        endpoints = [meta["registration_endpoint"], meta["authorization_endpoint"], meta["token_endpoint"],
                     meta.get("revocation_endpoint") or f"{base}/"]
        if not all(str(e).startswith(f"{base}/") for e in endpoints):
            raise ValueError
        client = json.loads(_http(meta["registration_endpoint"], {
            "client_name": "Anton", "redirect_uris": [settings.agent_callback()], "grant_types": ["authorization_code"],
            "response_types": ["code"], "token_endpoint_auth_method": "none"}, timeout=15)[1])["client_id"]
    except (AgentError, ValueError, KeyError, TypeError):
        raise AgentError(f"no encontré un T3 Code con T3 Connect en {base}.") from None
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    with connect() as db:
        person = person_of(ids)
        db.execute("INSERT INTO agents(person, base, rank, client, state, verifier, token_url, revoke, chat, at) VALUES "
                   "(?, ?, (SELECT COALESCE(MAX(rank) + 1, 0) FROM agents WHERE person = ?), ?, ?, ?, ?, ?, ?, ?) ON "
                   "CONFLICT(person, base) DO UPDATE SET client = excluded.client, token = '', state = excluded.state, "
                   "verifier = excluded.verifier, token_url = excluded.token_url, revoke = excluded.revoke, "
                   "chat = excluded.chat, at = excluded.at",
                   (person, base, person, client, state, verifier, meta["token_endpoint"],
                    meta.get("revocation_endpoint") or "", chat, iso(settings.now())))
    return f"{meta['authorization_endpoint']}?" + urlencode({
        "response_type": "code", "client_id": client, "redirect_uri": settings.agent_callback(),
        "code_challenge": challenge, "code_challenge_method": "S256", "scope": SCOPE, "state": state,
        "resource": f"{base}/mcp"})


def finish_link(state: str, code: str) -> tuple[str, bool]:
    with connect() as db:
        row = db.execute("SELECT * FROM agents WHERE state = ?", (state,)).fetchone() if state else None
    if row is None or not code:
        raise AgentError("este enlace ya se usó o venció. Pídele otro a Anton.")
    token = json.loads(_http(row["token_url"], {
        "grant_type": "authorization_code", "code": code, "redirect_uri": settings.agent_callback(),
        "client_id": row["client"], "code_verifier": row["verifier"], "resource": f"{row['base']}/mcp"},
        form=True)[1]).get("access_token")
    if not token:
        raise AgentError("T3 Code no entregó el acceso.")
    waiting = asked(row["person"])
    try:
        linked = {**row, "token": token}
        with _session(linked) as session:
            label = str(call(linked, "t3_environment_read", {}, session).get("label") or "")
    except AgentError as exc:
        log.info("un T3 Code no dijo el nombre de su compu: %s", exc)
        label = ""
    with connect() as db:
        db.execute("UPDATE agents SET token = ?, label = ?, state = NULL, verifier = NULL, at = ? WHERE person = ? AND "
                   "base = ?", (token, label, iso(settings.now()), row["person"], row["base"]))
    return row["person"], waiting


def unlink(ids: list[str]) -> bool:
    with connect() as db:
        rows = _own(db, ids)
    for row in rows:
        _forget(row)
    return any(row["token"] for row in rows)


def _forget(row) -> None:
    with connect() as db:
        db.execute("DELETE FROM agents WHERE person = ? AND base = ?", (row["person"], row["base"]))
        db.execute("DELETE FROM agent_threads WHERE person = ? AND base = ?", (row["person"], row["base"]))
    if row["token"] and row["revoke"]:
        try:
            _http(row["revoke"], {"token": row["token"], "token_type_hint": "access_token", "client_id": row["client"]},
                  form=True, timeout=15)
        except AgentError as exc:
            log.warning("no pude revocar el acceso a un T3 Code: %s", exc)


def _headers(row, session: str) -> dict:
    return {"Authorization": f"Bearer {row['token']}", "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18", **({"Mcp-Session-Id": session} if session else {})}


def _rpc(row, messages: list[dict], session: str = "") -> tuple[str, dict]:
    headers = _headers(row, session)
    answers = {}
    for message in messages:
        got, raw = _http(f"{row['base']}/mcp", message, headers=headers)
        session = got.get("mcp-session-id") or session
        headers["Mcp-Session-Id"] = session
        text = raw.decode(errors="replace")
        chunks = [ln[5:] for ln in text.splitlines() if ln.startswith("data:")] \
            if "text/event-stream" in got.get("content-type", "") else [text]
        for chunk in chunks:
            try:
                data = json.loads(chunk)
            except ValueError:
                continue
            if isinstance(data, dict) and "id" in data:
                answers[data["id"]] = data
    return session, answers


def _open(row) -> str:
    session, _ = _rpc(row, [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "anton", "version": "1.0.0"}}}])
    _rpc(row, [{"jsonrpc": "2.0", "method": "notifications/initialized"}], session)
    return session


@contextmanager
def _session(row):
    session = _open(row)
    try:
        yield session
    finally:
        if session:
            try:
                _http(f"{row['base']}/mcp", headers=_headers(row, session), timeout=10, method="DELETE")
            except AgentError as exc:
                log.info("un T3 Code no cerró la sesión de Anton: %s", exc)


def call(row, tool: str, args: dict, session: str) -> dict:
    answer = _rpc(row, [{"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                         "params": {"name": tool, "arguments": args}}], session)[1].get(2) or {}
    result = answer.get("result") or {}
    if answer.get("error") or result.get("isError"):
        said = answer.get("error", {}).get("message") or " ".join(
            c.get("text", "") for c in result.get("content") or [] if isinstance(c, dict))
        raise AgentError(f"T3 Code no aceptó {tool}: {said[:300]}")
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    text = "".join(c.get("text", "") for c in result.get("content") or [] if isinstance(c, dict))
    try:
        return json.loads(text)
    except ValueError:
        return {"text": text}


def _repo(link: str) -> str:
    try:
        return parse(link)[0]
    except GitHubError:
        return ""


def thread(ids: list[str], chat: str, name: str, request: str, project: str, repo: str, follow_up: bool) -> dict:
    request = str(request or "").strip()
    if not request:
        raise AgentError("falta «request»: qué tiene que hacer el hilo.")
    ask = {"person": person_of(ids), "chat": chat, "name": name, "request": request, "project": str(project or ""),
           "repo": _repo(repo), "follow_up": follow_up}
    with _launching:
        return _launch_or_hold(ids, ask)


def _launch_or_hold(ids: list[str], ask: dict) -> dict:
    done = _launch(ids, ask)
    if done is not None:
        return done
    _hold(ask)
    rows, _ = _targets(ids, ask)
    if not rows:
        return {"sin_agente": True, "message": "Todavía no tengo la dirección de su T3 Code; el encargo quedó "
                "guardado. Pídesela en una línea, con palabras normales (es la de T3 Connect: en T3 Code, Settings → "
                "Sharing & access). Cuando te la mande, escrita como sea, llama agent_link con ella: apenas te "
                "apruebe, el hilo se lanza solo."}
    where = _whose(rows[0]["person"], ask["person"], "su T3 Code")
    if any(row["token"] for row in rows):
        return {"guardado": True, "message": f"Ahora no responde {where} (¿la compu apagada o T3 cerrado?). Guardé el "
                "encargo y se lanza solo apenas responda. Dilo en una línea."}
    if any([relink(row) for row in rows]):
        return {"sin_agente": True, "message": f"Falta que aprueben a Anton en {where}: ya le mandé a su dueño, por "
                "privado, el botón para aprobarlo y, apenas lo apruebe, el hilo se lanza solo. Dilo en una línea."}
    return {"sin_agente": True, "message": f"Ahora no responde {where} (¿la compu apagada o T3 cerrado?) y falta que "
            "aprueben a Anton ahí. Guardé el encargo: apenas responda le mando a su dueño el botón para aprobarlo, y al "
            "aprobarlo el hilo se lanza solo. Dilo en una línea."}


def _launch(ids: list[str], ask: dict) -> dict | None:
    rows, last = _targets(ids, ask)
    limit = _guest_limit(ids, ask, last["repo"] if last is not None else ask["repo"])
    for row in rows:
        if not row["token"]:
            continue
        try:
            with _session(row) as session:
                return _run(row, ask, last, limit, session)
        except Revoked:
            _drop_token(row)
        except Unreachable:
            continue
    return None


def _run(row, ask: dict, last, limit: str, session: str) -> dict:
    request, project = ask["request"], "" if limit else ask["project"]
    if last is not None:
        call(row, "t3_thread_send", {"threadId": last["id"], "message": request + limit}, session)
        with connect() as db:
            db.execute("UPDATE agent_threads SET open = 1, chat = ?, at = ? WHERE id = ?",
                       (ask["chat"], iso(settings.now()), last["id"]))
        return {"hilo": last["title"], "message": "Se lo pasé al hilo. Dilo en una línea; cuando conteste, su "
                "respuesta llega aquí sola."}
    where = {"scratch": True}
    if project.strip():
        projects = call(row, "t3_project_list", {"limit": 200}, session).get("projects") or []
        want = plain(project)
        hit = [p for p in projects if want and want in plain(p.get("title") or p.get("name") or "")]
        if not hit:
            return {"proyectos": [p.get("title") or p.get("name") for p in projects],
                    "message": f"No hay un proyecto «{project}» en ese T3 Code. Elige uno de la lista o lánzalo "
                               "sin proyecto, en una carpeta nueva."}
        where = {"projectId": hit[0].get("projectId") or hit[0].get("id")}
    title = " ".join(request.split())[:60]
    try:
        launched = call(row, "t3_thread_launch", {"title": title, "message": request + CLOSING + limit,
                                                  "clientRequestId": uuid.uuid4().hex, **where}, session)
    except Unreachable:
        raise AgentError("T3 Code dejó de responder justo al lanzar el hilo y puede que sí lo haya lanzado: revísalo "
                         "ahí antes de pedirlo de nuevo.") from None
    if not launched.get("threadId"):
        raise AgentError("T3 Code no devolvió el hilo.")
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO agent_threads(id, person, base, asker, chat, name, title, at, repo) VALUES (?, ?, "
                   "?, ?, ?, ?, ?, ?, ?)", (launched["threadId"], row["person"], row["base"], ask["person"], ask["chat"],
                                      ask["name"], title, iso(settings.now()), ask["repo"]))
    return {"hilo": title, "compu": row["label"], "message": "Hilo lanzado en la compu que dice «compu». Dilo en una "
            "línea: cuando termine, su resultado llega aquí solo."}


def start(unloaded: threading.Event) -> None:
    threading.Thread(target=_watch, args=(unloaded,), name="anton-agents", daemon=True).start()


def _watch(unloaded: threading.Event) -> None:
    while not unloaded.wait(settings.seconds("ANTON_AGENT_POLL", 20).total_seconds()):
        try:
            watch()
        except Exception:
            log.exception("anton-agents")


def watch() -> None:
    with _launching:
        with connect() as db:
            unasked = db.execute("SELECT * FROM agents WHERE token = '' AND state IS NULL").fetchall()
        for row in unasked:
            relink(row)
        _asks()
    with connect() as db:
        rows = db.execute("SELECT t.*, a.base, a.token, a.client FROM agent_threads t JOIN agents a "
                          "ON a.person = t.person AND a.base = t.base AND a.token <> '' WHERE t.open = 1").fetchall()
    for row in rows:
        try:
            with _session(row) as session:
                _check(row, session)
        except Revoked:
            _drop_token(row)
            t3 = _whose(row["person"], row["asker"], "tu T3 Code")
            _say(row, f"{row['name'] or 'Oye'}, {t3} ya no me deja entrar, así que perdí de vista "
                      f"«{row['title']}». {'Te mando' if t3 == 'tu T3 Code' else 'Le mando a su dueño'} por privado el "
                      "botón para aprobarme otra vez.")
        except Unreachable:
            if not row["down"]:
                _mark(row["id"], down=1)
                t3 = _whose(row["person"], row["asker"], "tu T3 Code")
                _say(row, f"{row['name'] or 'Oye'}, {t3} no responde. ¿Estará apagada la compu? Sigo "
                          f"pendiente de «{row['title']}» y te aviso cuando termine.")
        except AgentError as exc:
            log.warning("hilo de un agente: %s", exc)


def _asks() -> None:
    with connect() as db:
        asks = db.execute("SELECT * FROM agent_asks ORDER BY at").fetchall()
    for ask in asks:
        try:
            done = _launch([ask["person"]], dict(ask))
        except AgentError as exc:
            done = {"error": str(exc)}
        if done is None:
            continue
        with connect() as db:
            db.execute("DELETE FROM agent_asks WHERE person = ?", (ask["person"],))
        who = ask["name"] or "Oye"
        if done.get("error"):
            text = f"{who}, no pude lanzar el hilo que me pediste: {done['error']}"
        elif done.get("proyectos") is not None:
            found = ", ".join(map(str, done["proyectos"]))
            text = f"{who}, no encontré el proyecto «{ask['project']}». " + (
                f"Tienes: {found}. ¿En cuál lo lanzo?" if found else "Ese T3 Code todavía no tiene proyectos.")
        elif ask["follow_up"]:
            text = f"{who}, ya le pasé a tu hilo «{done['hilo']}» lo que me dijiste."
        else:
            text = (f"{who}, ya lancé tu hilo «{done['hilo']}»" + (f" en {done['compu']}" if done["compu"] else "")
                    + ". Te aviso aquí cuando termine.")
        _say({"chat": ask["chat"], "asker": ask["person"]}, text)


def _mark(thread_id: str, **values) -> None:
    with connect() as db:
        db.execute(f"UPDATE agent_threads SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                   (*values.values(), thread_id))


def _say(row, text: str) -> None:
    try:
        group.notify(row["chat"] if row["chat"].endswith("@g.us") else jid(row["asker"]), text)
    except bridge.BridgeError as exc:
        log.warning("aviso de un hilo sin enviar: %s", exc)


def _full_text(row, item: dict, session: str) -> str:
    text = item["text"]
    while item.get("textTruncated"):
        rest = call(row, "t3_thread_read", {"threadId": row["id"], "itemId": item.get("itemId"),
                                            "textOffset": item.get("nextTextOffset"), "maxCharsPerItem": 20000}, session)
        item = next(iter(rest.get("items") or []), {})
        if not item.get("text"):
            raise AgentError("T3 Code no entregó el mensaje completo de un hilo")
        text += item["text"]
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _check(row, session: str) -> None:
    read = call(row, "t3_thread_read", {"threadId": row["id"], "limit": 20}, session)
    info = read.get("thread") or {}
    run = str(info.get("latestRunId") or "")
    if row["down"]:
        _mark(row["id"], down=0)
    who = row["name"] or "Oye"
    if info.get("status") in ACTIVE:
        questions = info.get("pendingQuestionRequestIds") or []
        waiting = int(info.get("pendingRequestCount") or 0)
        mark = f"{run}:{waiting}"
        if not waiting or row["asked"] == mark:
            return
        asked = []
        for request in questions:
            got = call(row, "t3_pending_request", {"action": "read", "threadId": row["id"], "requestId": request},
                       session)
            for q in got.get("questions") or []:
                options = " / ".join(o.get("label", "") for o in q.get("options") or [])
                asked.append(f"• {q.get('question') or q.get('header')}" + (f" ({options})" if options else ""))
        text = (f"{who}, tu hilo «{row['title']}» te pregunta:\n" + "\n".join(asked)
                + "\n\nResponde a este mensaje y le paso lo que digas.") if asked else (
            f"{who}, tu hilo «{row['title']}» espera que aprueben algo en "
            f"{_whose(row['person'], row['asker'], 'tu T3 Code')}. Desde aquí no puedo hacerlo por ti.")
        _say(row, text)
        _mark(row["id"], asked=mark)
        return
    if not run or run == row["done"]:
        return
    items = [i for i in read.get("items") or [] if i.get("type") == "assistant_message" and i.get("text")]
    items.sort(key=lambda i: i.get("position") or 0)
    result = next((i for i in reversed(items) if i.get("runId") == run), None)
    last = _full_text(row, result, session) if result else ""
    if not last and info.get("status") != "failed":
        return
    if not last:
        text = f"{who}, tu hilo «{row['title']}» falló sin decir nada. Míralo en " + _whose(
            row["person"], row["asker"], "tu T3 Code") + "."
    else:
        text = f"{who}, tu hilo «{row['title']}» terminó:\n\n{last.strip() or '(no dejó mensaje)'}"
    _say(row, text)
    _mark(row["id"], done=run, open=0, asked="")
