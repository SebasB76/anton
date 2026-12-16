from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import threading
import time
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlencode, urlsplit

from . import bridge, group, settings
from .store import aliases, connect, iso, jid, plain

log = logging.getLogger("anton")

SCOPE = "orchestration:read orchestration:operate"
ACTIVE = {"queued", "preparing", "starting", "running", "waiting"}
CLOSING = ("\n\nQuien pidió esto solo ve WhatsApp, nunca esta máquina: entrega todo en enlaces públicos que se abran "
           "desde el teléfono. Una página o un MVP, publícalo (por ejemplo con here.now); código o un repositorio, "
           "súbelo a GitHub y da el enlace del PR o del repositorio. Nunca entregues una ruta local. Cuando termines, "
           "cierra con un resumen corto en español, para leerlo en WhatsApp, con esos enlaces.")


class AgentError(group.GroupError):
    pass


class Unreachable(AgentError):
    pass


class Revoked(AgentError):
    pass


def _http(url: str, data: dict | None = None, *, form: bool = False, headers: dict | None = None,
          timeout: float = 30) -> tuple[dict, bytes]:
    body = None
    if data is not None:
        body = urlencode(data).encode() if form else json.dumps(data).encode()
    req = urllib.request.Request(url, data=body, method="POST" if body is not None else "GET", headers={
        "Content-Type": "application/x-www-form-urlencoded" if form else "application/json", "User-Agent": "anton/1.0",
        **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise Revoked("tu T3 Code ya no acepta a Anton") from None
        raise AgentError(f"T3 Code respondió {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise Unreachable("tu T3 Code no responde") from None


def _person(ids: list[str]) -> str:
    found = aliases(ids)
    if not found:
        raise AgentError("no sé quién eres.")
    return min(found, key=len)


def _link(db, ids: list[str]):
    found = aliases(ids)
    marks = ",".join("?" * len(found))
    return db.execute(f"SELECT * FROM agents WHERE person IN ({marks}) AND token <> ''", found).fetchone() \
        if found else None


def start_link(ids: list[str], chat: str, address: str) -> str:
    parts = urlsplit(address.strip() if "://" in address else f"https://{address.strip()}")
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise AgentError("esa no parece la dirección de un T3 Code (algo como https://….t3coderelay.com).")
    base = f"{parts.scheme}://{parts.netloc}"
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
        db.execute("INSERT OR REPLACE INTO agents(person, base, client, state, verifier, token_url, revoke, chat, at) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (_person(ids), base, client, state, verifier,
                                                         meta["token_endpoint"], meta.get("revocation_endpoint") or "",
                                                         chat, iso(settings.now())))
    return f"{meta['authorization_endpoint']}?" + urlencode({
        "response_type": "code", "client_id": client, "redirect_uri": settings.agent_callback(),
        "code_challenge": challenge, "code_challenge_method": "S256", "scope": SCOPE, "state": state,
        "resource": f"{base}/mcp"})


def finish_link(state: str, code: str) -> str:
    with connect() as db:
        row = db.execute("SELECT * FROM agents WHERE state = ?", (state,)).fetchone() if state else None
    if row is None or not code:
        raise AgentError("este enlace ya se usó o venció: pídele a Anton uno nuevo.")
    token = json.loads(_http(row["token_url"], {
        "grant_type": "authorization_code", "code": code, "redirect_uri": settings.agent_callback(),
        "client_id": row["client"], "code_verifier": row["verifier"], "resource": f"{row['base']}/mcp"},
        form=True)[1]).get("access_token")
    if not token:
        raise AgentError("T3 Code no entregó el acceso.")
    with connect() as db:
        db.execute("UPDATE agents SET token = ?, state = NULL, verifier = NULL, at = ? WHERE person = ?",
                   (token, iso(settings.now()), row["person"]))
    return row["person"]


def unlink(ids: list[str]) -> bool:
    with connect() as db:
        row = _link(db, ids)
        if row is None:
            return False
        db.execute("DELETE FROM agents WHERE person = ?", (row["person"],))
        db.execute("DELETE FROM agent_threads WHERE person = ?", (row["person"],))
    if row["revoke"]:
        try:
            _http(row["revoke"], {"token": row["token"], "token_type_hint": "access_token", "client_id": row["client"]},
                  form=True, timeout=15)
        except AgentError as exc:
            log.warning("no pude revocar el acceso a un T3 Code: %s", exc)
    return True


def _rpc(row, messages: list[dict], session: str = "") -> tuple[str, dict]:
    headers = {"Authorization": f"Bearer {row['token']}", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": "2025-06-18", **({"Mcp-Session-Id": session} if session else {})}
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


def call(row, tool: str, args: dict) -> dict:
    session, _ = _rpc(row, [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "anton", "version": "1.0.0"}}}])
    _rpc(row, [{"jsonrpc": "2.0", "method": "notifications/initialized"}], session)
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


def thread(ids: list[str], chat: str, name: str, request: str, project: str, follow_up: bool) -> dict:
    request = str(request or "").strip()
    if not request:
        raise AgentError("falta «request»: qué tiene que hacer el hilo.")
    with connect() as db:
        row = _link(db, ids)
        if row is None:
            return {"sin_agente": True, "message": "Esta persona no tiene su T3 Code vinculado. Explícale en una línea "
                    "que lo vincule escribiéndote «@anton vincula mi agente <la dirección de su T3 Code>» (en T3 Code: "
                    "Settings → Sharing & access, la dirección de T3 Connect)."}
        last = db.execute("SELECT * FROM agent_threads WHERE person = ? ORDER BY chat = ? DESC, at DESC LIMIT 1",
                          (row["person"], chat)).fetchone() if follow_up else None
    if follow_up and last is None:
        raise AgentError("no tiene un hilo abierto conmigo: lanza uno nuevo.")
    try:
        if last is not None:
            call(row, "t3_thread_send", {"threadId": last["id"], "message": request})
            with connect() as db:
                db.execute("UPDATE agent_threads SET open = 1, chat = ?, at = ? WHERE id = ?",
                           (chat, iso(settings.now()), last["id"]))
            return {"hilo": last["title"], "message": "Se lo pasé al hilo. Dilo en una línea; cuando conteste, su "
                    "respuesta llega aquí sola."}
        where = {"scratch": True}
        if project.strip():
            projects = call(row, "t3_project_list", {"limit": 200}).get("projects") or []
            want = plain(project)
            hit = [p for p in projects if want and want in plain(p.get("title") or p.get("name") or "")]
            if not hit:
                return {"proyectos": [p.get("title") or p.get("name") for p in projects],
                        "message": f"No hay un proyecto «{project}» en su T3 Code. Elige uno de la lista o lánzalo "
                                   "sin proyecto, en una carpeta nueva."}
            where = {"projectId": hit[0].get("projectId") or hit[0].get("id")}
        title = " ".join(request.split())[:60]
        launched = call(row, "t3_thread_launch", {"title": title, "message": request + CLOSING,
                                                  "clientRequestId": uuid.uuid4().hex, **where})
    except Revoked:
        _forget(row["person"])
        raise AgentError("su T3 Code ya no acepta a Anton (el acceso venció o lo revocaron): que lo vincule de "
                         "nuevo.") from None
    except Unreachable:
        raise AgentError("su T3 Code no responde (¿la compu apagada o T3 cerrado?). Que lo intente cuando esté "
                         "prendido.") from None
    if not launched.get("threadId"):
        raise AgentError("T3 Code no devolvió el hilo.")
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO agent_threads(id, person, chat, name, title, at) VALUES (?, ?, ?, ?, ?, ?)",
                   (launched["threadId"], row["person"], chat, name, title, iso(settings.now())))
    return {"hilo": title, "message": "Hilo lanzado en su T3 Code. Dilo en una línea: cuando termine, su resultado "
            "llega aquí solo."}


def _forget(person: str) -> None:
    with connect() as db:
        db.execute("DELETE FROM agents WHERE person = ?", (person,))
        db.execute("UPDATE agent_threads SET open = 0 WHERE person = ?", (person,))


def start() -> None:
    threading.Thread(target=_watch, name="anton-agents", daemon=True).start()


def _watch() -> None:
    while True:
        time.sleep(settings.seconds("ANTON_AGENT_POLL", 20).total_seconds())
        try:
            watch()
        except Exception:
            log.exception("anton-agents")


def watch() -> None:
    with connect() as db:
        rows = db.execute("SELECT t.*, a.base, a.token, a.client FROM agent_threads t JOIN agents a "
                          "ON a.person = t.person AND a.token <> '' WHERE t.open = 1").fetchall()
    for row in rows:
        try:
            _check(row)
        except Revoked:
            _forget(row["person"])
            _say(row, f"{row['name'] or 'Oye'}, tu T3 Code ya no acepta a Anton (el acceso venció o lo revocaste), "
                      f"así que dejé de seguir «{row['title']}». Vincúlalo de nuevo cuando quieras.")
        except Unreachable:
            if not row["down"]:
                _mark(row["id"], down=1)
                _say(row, f"{row['name'] or 'Oye'}, tu T3 Code no responde (¿la compu apagada?). Sigo pendiente de "
                          f"«{row['title']}» y aviso cuando vuelva.")
        except AgentError as exc:
            log.warning("hilo de un agente: %s", exc)


def _mark(thread_id: str, **values) -> None:
    with connect() as db:
        db.execute(f"UPDATE agent_threads SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                   (*values.values(), thread_id))


def _say(row, text: str) -> None:
    try:
        group.notify(row["chat"] if row["chat"].endswith("@g.us") else jid(row["person"]), text[:3800])
    except bridge.BridgeError as exc:
        log.warning("aviso de un hilo sin enviar: %s", exc)


def _check(row) -> None:
    read = call(row, "t3_thread_read", {"threadId": row["id"], "limit": 20})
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
            got = call(row, "t3_pending_request", {"action": "read", "threadId": row["id"], "requestId": request})
            for q in got.get("questions") or []:
                options = " / ".join(o.get("label", "") for o in q.get("options") or [])
                asked.append(f"• {q.get('question') or q.get('header')}" + (f" ({options})" if options else ""))
        text = (f"{who}, tu hilo «{row['title']}» te pregunta:\n" + "\n".join(asked)
                + "\n\nRespóndeme «@anton dile al hilo que…».") if asked else (
            f"{who}, tu hilo «{row['title']}» espera que apruebes algo en tu T3 Code: desde aquí no se puede aprobar.")
        _say(row, text)
        _mark(row["id"], asked=mark)
        return
    if not run or run == row["done"]:
        return
    items = [i for i in read.get("items") or [] if i.get("type") == "assistant_message" and i.get("text")]
    items.sort(key=lambda i: i.get("position") or 0)
    last = next((i["text"] for i in reversed(items) if i.get("runId") == run), "")
    if not last and info.get("status") != "failed":
        return
    if not last:
        text = f"{who}, tu hilo «{row['title']}» falló sin decir nada. Míralo en tu T3 Code."
    else:
        text = f"{who}, tu hilo «{row['title']}» terminó:\n\n{last.strip() or '(no dejó mensaje)'}"
    _say(row, text)
    _mark(row["id"], done=run, open=0, asked="")
