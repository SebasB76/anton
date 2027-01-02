"""Anton's web server, on the port Coolify publishes (ANTON_PUBLIC_URL):

- /g/: the pages Anton sends as WhatsApp buttons (anton/web/), their data in the URL fragment, so the server never
  sees it; a config page saves to POST /g/api/save/<box>, a one-time mailbox for one admin and one group; a game
  reads and saves its group's scores or picks at /g/api/{scores,picks}/<board> (games.py); the finance page carries no data in its link: it trades a
  single-use ticket for a cookie at /g/api/finance/open and reads from there (finance.py).
- /g/api/finance/mail: the bank notices a person's own Gmail script sends, with that group's key as a Bearer token.
- /agent/callback: where a person's T3 Code sends them back after they approve Anton (agent.py).
- /health for Docker.
- /admin/* for the captain's agent, with the admin key as a Bearer token (ANTON_ADMIN_KEY_SHA256 holds its hash): pairing the WhatsApp number with a code
  typed on the phone, the number's WhatsApp name and photo (anton/avatar.jpg), the X accounts a group or the captain
  has watched, the GitHub organizations a group reads whole (/admin/github), the weekly limits of the captain's coding agents his laptops send, what Anton was asked to do as a group
  admin (/admin/actions), and Anton's state with the end of its logs.
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import shutil
import socketserver
import sqlite3
import subprocess
import threading
from contextlib import closing
from datetime import datetime
from functools import cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html import escape
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit

from . import agent, bridge, finance, fund, games, github, group, moderation, project, quota, settings, store, voice, watch
from .setup import write_config, write_env

log = logging.getLogger("anton")
WEB = settings.PACKAGE / "web"
MAX_BODY = 16 * 1024
VERSIONED = re.compile(rb"((?:fonts/)?[\w-]+\.(?:js|css|json|svg|woff2))\?v=\w+")
GAME = re.compile(r"/g/api/(scores|picks)/([\w-]{10,64})")
_PAIRING: dict = {}
AGENT_PAGE = """<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="theme-color" content="#000000">
  <title>{title}</title>
  <link rel="icon" href="/g/anton.svg">
  <link rel="stylesheet" href="/g/base.css?v=11">
  <link rel="stylesheet" href="/g/app.css?v=11">
</head>
<body>
  <main>
    <section class="message">
      <img src="/g/{face}.svg" alt="" width="88" height="88">
      <h1>{title}</h1>
      <p>{text}</p>{back}
    </section>
  </main>
</body>
</html>
"""


@cache
def asset(name: str) -> tuple[bytes, str]:
    body = stamped((WEB / name).read_bytes())
    return body, hashlib.sha256(body).hexdigest()[:12]


def stamped(body: bytes) -> bytes:
    return VERSIONED.sub(lambda m: m[1] + b"?v=" + asset(m[1].decode())[1].encode(), body)


def start() -> None:
    try:
        server = ServerWithoutNameLookup(("0.0.0.0", settings.port()), Handler)
    except OSError as exc:  # a plugin reload in the same gateway: the first server keeps serving
        log.info("web de Anton ya corriendo (%s)", exc)
        return
    threading.Thread(target=server.serve_forever, name="anton-web", daemon=True).start()
    log.info("web de Anton en el puerto %s", settings.port())


class ServerWithoutNameLookup(ThreadingHTTPServer):
    server_bind = socketserver.TCPServer.server_bind


class Handler(BaseHTTPRequestHandler):
    timeout = settings.seconds("ANTON_WEB_TIMEOUT", 30).total_seconds()

    def log_message(self, *args):
        pass

    def _send(self, status: int, body: bytes, kind: str = "application/json; charset=utf-8", cookie: str = "",
              keep: str = "", tag: str = "") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if not kind.startswith("font/"):
            self.send_header("Vary", "Accept-Encoding")
            if body and "gzip" in self.headers.get("Accept-Encoding", ""):
                body = gzip.compress(body, 6)
                self.send_header("Content-Encoding", "gzip")
        if status != 304:
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", keep or (
            "no-store" if kind.startswith("application/json") else "public, max-age=300"))
        self.send_header("X-Content-Type-Options", "nosniff")
        if tag:
            self.send_header("ETag", tag)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data, cookie: str = "") -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), cookie=cookie)

    def _bearer(self) -> str:
        return self.headers.get("Authorization", "").removeprefix("Bearer ").strip()

    def _admin(self) -> bool:
        want = settings.admin_key_hash()
        given = self._bearer()
        return bool(want and given) and hmac.compare_digest(hashlib.sha256(given.encode()).hexdigest(), want)

    def _finance(self, name: str) -> None:
        sent = SimpleCookie(self.headers.get("Cookie") or "").get(finance.COOKIE)
        try:
            if name == "mail":
                return self._json(200, finance.receive(self._bearer(), self._body(finance.MAX_MAIL_BODY), settings.now()))
            data, device = finance.serve(name, self._body(), sent.value if sent else "", settings.now())
        except finance.Denied as exc:
            return self._json(410 if name == "mail" else 403, {"error": str(exc)})
        except group.GroupError as exc:
            return self._json(400, {"error": str(exc)})
        return self._json(200, data, f"{finance.COOKIE}={device}; Max-Age={int(finance.DEVICE_TTL.total_seconds())}; "
                                     "Path=/g/api/finance; HttpOnly; Secure; SameSite=Strict" if device else "")

    def _fund(self, name: str) -> None:
        sent = SimpleCookie(self.headers.get("Cookie") or "").get(fund.COOKIE)
        try:
            data, device = fund.serve(name, self._body(), sent.value if sent else "", settings.now())
        except fund.Denied as exc:
            return self._json(403, {"error": str(exc)})
        except group.GroupError as exc:
            return self._json(400, {"error": str(exc)})
        return self._json(200, data, f"{fund.COOKIE}={device}; Max-Age={int(fund.KEY_TTL.total_seconds())}; "
                                     "Path=/g/api/fund; HttpOnly; Secure; SameSite=Strict" if device else "")

    def _body(self, limit: int = MAX_BODY) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= limit:
            return {}
        try:
            data = json.loads(self.rfile.read(length))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            return self._json(200, {"ok": True, "paired": paired(), "whatsapp": whatsapp()})
        if path == "/":
            return self._send(200, "Anton".encode(), "text/plain; charset=utf-8")
        if path == "/g":
            self.send_response(301)
            self.send_header("Location", "/g/")
            self.end_headers()
            return None
        if m := GAME.fullmatch(path):
            return self._game(m[1], m[2])
        if path.startswith("/g/"):
            name = path[3:] or "index.html"
            file = (WEB / name).resolve()
            if WEB.resolve() not in file.parents or not file.is_file():
                return self._json(404, {"error": "no existe"})
            kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            body, version = asset(str(file.relative_to(WEB.resolve())))
            asked, tag = parse_qs(urlsplit(self.path).query).get("v", [""])[0], f'W/"{version}"'
            known = version in self.headers.get("If-None-Match", "")
            return self._send(304 if known else 200, b"" if known else body,
                              kind + ("; charset=utf-8" if kind.startswith("text/") or kind.endswith("javascript") else ""),
                              keep="public, max-age=31536000, immutable" if asked == version else
                              "no-cache" if asked else "public, max-age=300", tag=tag)
        if path == "/agent/callback":
            return self._agent_callback()
        if path == "/admin/status" and self._admin():
            return self._json(200, status())
        if path == "/admin/actions" and self._admin():
            return self._json(200, {"actions": moderation.audit()})
        return self._json(404, {"error": "no existe"})

    def _game(self, what: str, board: str, played: dict | None = None) -> None:
        try:
            if what == "scores":
                return self._json(200, {"rows": games.scores(board, settings.now(), played)})
            return self._json(200, {"picks": games.picks(board, settings.now(), played)})
        except games.GameError as exc:
            return self._json(400, {"error": str(exc)})

    def _agent_callback(self) -> None:
        query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        try:
            if query.get("error"):
                raise agent.AgentError("no se aprobó el acceso. Si fue sin querer, pídele otro enlace a Anton.")
            person, waiting = agent.finish_link(query.get("state", ""), query.get("code", ""))
        except agent.AgentError as exc:
            said = str(exc)
            return self._agent_page(400, "anton-oops", "No quedó vinculado", said[:1].upper() + said[1:])
        try:
            group.notify(store.jid(person), "Listo ✅ Tu T3 Code quedó vinculado. " + (
                "Ahora lanzo lo que me pediste." if waiting else
                "Ya puedes pedirme hilos aquí o en cualquier grupo."))
        except bridge.BridgeError as exc:
            log.warning("vinculado sin aviso por WhatsApp: %s", exc)
        return self._agent_page(200, "anton-happy", "Listo, ya quedó", "Tu T3 Code quedó vinculado. " + (
            "Ahora lanzo lo que me pediste." if waiting else "Ya puedes pedirme hilos por WhatsApp."))

    def _agent_page(self, status: int, face: str, title: str, text: str) -> None:
        number = settings.own_number()
        back = f'\n      <a class="btn btn-accent" href="https://wa.me/{number}">Volver a WhatsApp</a>' if number else ""
        self._send(status, stamped(AGENT_PAGE.format(face=face, title=title, text=escape(text), back=back).encode()),
                   "text/html; charset=utf-8")

    def do_POST(self):
        path = urlsplit(self.path).path
        if m := re.fullmatch(r"/g/api/save/([\w-]{10,64})", path):
            try:
                chat, text = group.apply_page(m[1], self._body(), settings.now())
            except group.GroupError as exc:
                return self._json(410, {"error": str(exc)})
            told = True
            try:
                group.notify(chat, text)
            except bridge.BridgeError as exc:
                told = False
                log.warning("guardado de la página sin aviso al grupo: %s", exc)
            return self._json(200, {"ok": True, "told": told})
        if m := GAME.fullmatch(path):
            return self._game(m[1], m[2], self._body())
        if m := re.fullmatch(r"/g/api/finance/(\w{1,20})", path):
            return self._finance(m[1])
        if m := re.fullmatch(r"/g/api/fund/(page|confirm|reject)", path):
            return self._fund(m[1])
        if path == "/admin/pair" and self._admin():
            body = self._body()
            return self._json(200, pair(re.sub(r"\D", "", str(body.get("number") or "")), bool(body.get("force"))))
        if path == "/admin/agent" and self._admin():
            captain, wanted = store.jid(settings.captain()), self._body().get("addresses")
            try:
                done = agent.choose([captain], captain, [str(a) for a in wanted] if isinstance(wanted, list) else [])
            except agent.AgentError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"agents": done})
        if path == "/admin/agent/people" and self._admin():
            body = self._body()
            names = body.get("people")
            if not isinstance(names, list):
                return self._json(400, {"error": "falta «people»: la lista completa de quienes pueden lanzar hilos."})
            try:
                return self._json(200, {"people": agent.invite([str(n) for n in names],
                                                                   str(body.get("organization") or "").strip())})
            except agent.AgentError as exc:
                return self._json(400, {"error": str(exc)})
        if path == "/admin/github" and self._admin():
            body = self._body()
            names = body.get("groups")
            if not isinstance(names, list):
                return self._json(400, {"error": "falta «groups»: la lista completa de grupos que leen esa organización."})
            try:
                return self._json(200, github.open_org(str(body.get("organization") or ""),
                                                       [admin_chat(str(n)) for n in names]))
            except group.GroupError as exc:
                return self._json(400, {"error": str(exc)})
        if path == "/admin/watch" and self._admin():
            body = self._body()
            try:
                chat = admin_chat(str(body.get("chat") or ""))
                done = watch.add(chat, "el capitán", str(body.get("account") or ""), str(body.get("about") or ""),
                                 settings.now())
            except group.GroupError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"chat": chat, **done})
        if path == "/admin/fund" and self._admin():
            body = self._body()
            try:
                chat = admin_chat(str(body.pop("chat", "")))
                return self._json(200, {"chat": chat, **fund.administer(chat, body, settings.now())})
            except group.GroupError as exc:
                return self._json(400, {"error": str(exc)})
        if path == "/admin/project" and self._admin():
            body = self._body()
            try:
                chat = _project_chat(str(body.get("chat") or "").strip())
                done = project.admin_configure(chat, body, settings.now())
            except group.GroupError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"chat": chat, **done})
        if path == "/admin/usage" and self._admin():
            try:
                return self._json(200, quota.save(self._body().get("limits"), settings.now()))
            except group.GroupError as exc:
                return self._json(400, {"error": str(exc)})
        if path == "/admin/profile" and self._admin():
            name = str(self._body().get("name") or "Anton")
            try:
                bridge._call("POST", "anton/profile", {"name": name, "picture": str(settings.PACKAGE / "avatar.jpg")})
            except bridge.BridgeError as exc:
                return self._json(502, {"error": str(exc)})
            return self._json(200, {"ok": True, "name": name})
        return self._json(404, {"error": "no existe"})


def admin_chat(name: str) -> str:
    if name == "captain":
        return group.captain_chat()
    with store.connect() as conn:
        rows = [(r["chat"], json.loads(r["data"])) for r in conn.execute("SELECT chat, data FROM groups")]
    found = [chat for chat, data in rows if data.get("name") == name and not data.get("left_at")]
    if len(found) != 1:
        names = sorted({str(d.get("name")) for _, d in rows if not d.get("left_at")})
        raise group.GroupError(f"{'varios grupos' if found else 'ningún grupo'} se llama «{name}». «chat» es "
                               f"«captain» o uno de: {', '.join(names)}.")
    return found[0]


def _project_chat(name: str) -> str:
    if name.endswith("@g.us"):
        with store.connect() as conn:
            if not store.known(conn, name):
                store.admins(conn, name, settings.now())
            if store.load(conn, name).get("left_at"):
                raise group.GroupError("ya no estoy en ese grupo.")
        return name
    chat = admin_chat(name)
    if not chat.endswith("@g.us"):
        raise group.GroupError("el modo proyecto solo va en un grupo.")
    return chat


def paired() -> bool:
    return settings.whatsapp_linked()


def whatsapp() -> str:
    """What the bridge says: connected, disconnected (reconnecting, or a session WhatsApp closed), or off."""
    try:
        return str(bridge._call("GET", "health", timeout=3).get("status") or "unknown")
    except bridge.BridgeError:
        return "off"


def pair(number: str, force: bool = False) -> dict:
    """Links the number with an 8-character code typed on its phone (WhatsApp → Dispositivos vinculados → Vincular
    con el número de teléfono). Once linked, the gateway restarts so its WhatsApp starts with that session.

    A session that is not connected (WhatsApp closes a linked device left offline for weeks), or any session with
    `force`, is set aside first (session.old-<date>, never deleted) and the gateway restarts without WhatsApp; the
    next call then shows the code. `force` is how an old session gets what only a new link declares, such as the
    history a group admin shares when adding Anton."""
    if paired():
        state = whatsapp()
        if state == "connected" and not force:
            return {"paired": True, "whatsapp": state}
        session = settings.whatsapp_session()
        os.replace(session, session.with_name(f"session.old-{datetime.now():%Y%m%d-%H%M%S}"))
        _whatsapp_enabled(False)
        log.warning("sesión de WhatsApp apartada (%s): reinicio el gateway sin WhatsApp para vincular de nuevo", state)
        threading.Timer(1.0, os.kill, (os.getpid(), 15)).start()
        return {"paired": False, "whatsapp": state, "restarting": True,
                "next": "en un minuto vuelve a llamar con «number» para recibir el código"}
    if not number:
        return {"error": "falta «number»: el número de Anton con su código de país, sin «+»."}
    running = _PAIRING.get("proc")
    if running is not None and running.poll() is None:
        running.terminate()
        running.wait(timeout=10)
    session = settings.whatsapp_session()
    shutil.rmtree(session, ignore_errors=True)
    session.mkdir(parents=True)
    proc = subprocess.Popen(["node", str(settings.PACKAGE / "bridge" / "pair.mjs"), str(session), number],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            env={**os.environ, "BAILEYS_DIR": os.environ.get("ANTON_BAILEYS_DIR", "")})
    _PAIRING.update(proc=proc, code="", lines=[])
    threading.Thread(target=_watch, args=(proc,), daemon=True).start()
    for _ in range(60):
        if _PAIRING.get("code") or _PAIRING["proc"].poll() is not None:
            break
        threading.Event().wait(0.5)
    return {"code": _PAIRING.get("code"), "lines": _PAIRING.get("lines", [])[-5:]}


def _watch(proc) -> None:
    for raw in proc.stdout:
        if _PAIRING.get("proc") is not proc:
            return
        text = raw.strip()
        _PAIRING["lines"].append(text)
        if m := re.search(r"\b([0-9A-Z]{4}-[0-9A-Z]{4})\b", text):
            _PAIRING["code"] = m[1]
    if proc.wait() == 0 and paired():
        log.info("WhatsApp vinculado: reinicio el gateway para encenderlo")
        _whatsapp_enabled(True)
        os.kill(os.getpid(), 15)  # s6 starts the gateway again, now with WhatsApp on


def _whatsapp_enabled(on: bool) -> None:
    write_config(settings.home() / "config.yaml", {"whatsapp": {"enabled": on}})
    write_env(settings.home() / ".env", {}, drop=("WHATSAPP_ENABLED",))


def model_tools() -> dict[str, list[str]]:
    state = settings.home() / "state.db"
    if not state.exists():
        return {}
    try:
        with closing(sqlite3.connect(f"file:{state}?mode=ro", uri=True, timeout=5)) as db:
            rows = db.execute("SELECT s.chat_id, COALESCE(p.prompt, s.tool_names) FROM sessions s LEFT JOIN system_prompts p "
                              "ON p.hash = s.tool_names WHERE s.source = 'whatsapp' AND s.tool_names IS NOT NULL "
                              "ORDER BY COALESCE(s.last_activity_at, s.started_at)").fetchall()
        return {chat: sorted(tool["function"]["name"] for tool in json.loads(pin)["tools"]) for chat, pin in rows}
    except (sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        log.warning("no supe qué herramientas ve el modelo: %s", exc)
        return {}


def status() -> dict:
    tools = model_tools()
    with store.connect() as conn:
        groups = []
        for row in conn.execute("SELECT chat, data FROM groups"):
            data = json.loads(row["data"])
            count = conn.execute("SELECT COUNT(*) n FROM messages WHERE chat = ?", (row["chat"],)).fetchone()["n"]
            groups.append({"name": data.get("name"), "messages": count, "mode": data.get("mode"),
                           "anton_is_admin": (data.get("admins") or {}).get("anton"), "model_tools": tools.get(row["chat"]),
                           "roles": [f"{r['title']} ({r['state']})" for r in data.get("roles") or []],
                           "history": data.get("history"), "left": bool(data.get("left_at")),
                           "finance": finance.status(conn, row["chat"]), "fund": fund.summary(conn, row["chat"]),
                           "project": project.status(conn, row["chat"])})
        turns = conn.execute("SELECT COUNT(*) n FROM turns").fetchone()["n"]
        agents = [{"t3": urlsplit(r["base"]).netloc, "computer": r["label"], "linked": bool(r["token"]), "waiting_approval": bool(r["state"]),
                   "asked": bool(r["asked"])} for r in conn.execute(
            "SELECT a.base, a.label, a.token, a.state, k.person IS NOT NULL asked FROM agents a LEFT JOIN "
            "agent_asks k ON k.person = a.person ORDER BY a.person, a.rank")]
        guests = [{"name": r["name"], "organization": r["org"]} for r in conn.execute(
            "SELECT name, org FROM agent_guests ORDER BY name")]
        hub = github.status(conn)
    logs = {}
    files = {name: settings.home() / "logs" / name for name in ("errors.log", "agent.log")}
    files["bridge.log"] = settings.whatsapp_session().parent / "bridge.log"
    for name, file in files.items():
        if file.exists():
            lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
            logs[name] = [line for line in lines if re.match(r"20\d\d-|\{", line)][-80:]
    home = settings.home() / "anton" / "home.json"
    return {"paired": paired(), "whatsapp": whatsapp(), "public_url": settings.public_url(), "groups": groups,
            "pending_turns": turns, "quotas": quota.listed(), "voice": voice.status(), "agents": agents, "agent_guests": guests, "github": hub, "home": json.loads(home.read_text()) if home.exists() else None, "logs": logs}
