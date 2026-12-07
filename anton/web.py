"""Anton's web server, on the port Coolify publishes (ANTON_PUBLIC_URL):

- /g/: the pages Anton sends as WhatsApp buttons (anton/web/), their data in the URL fragment, so the server never
  sees it; a config page saves to POST /g/api/save/<box>, a one-time mailbox for one admin and one group.
- /health for Docker.
- /admin/* for the captain's agent, with ANTON_ADMIN_KEY as a Bearer token: pairing the WhatsApp number with a code
  typed on the phone, and Anton's state with the end of its logs.
"""

from __future__ import annotations

import hmac
import json
import logging
import mimetypes
import os
import re
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import bridge, group, settings, store

log = logging.getLogger("anton")
WEB = settings.PACKAGE / "web"
MAX_BODY = 16 * 1024
_PAIRING: dict = {}


def start() -> None:
    try:
        server = ThreadingHTTPServer(("0.0.0.0", settings.port()), Handler)
    except OSError as exc:  # a plugin reload in the same gateway: the first server keeps serving
        log.info("web de Anton ya corriendo (%s)", exc)
        return
    threading.Thread(target=server.serve_forever, name="anton-web", daemon=True).start()
    log.info("web de Anton en el puerto %s", settings.port())


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status: int, body: bytes, kind: str = "application/json; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if kind.startswith("application/json") else "public, max-age=300")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode())

    def _admin(self) -> bool:
        key = settings.admin_key()
        given = self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        return bool(key) and hmac.compare_digest(given.encode(), key.encode())

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_BODY:
            return {}
        try:
            data = json.loads(self.rfile.read(length))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            return self._json(200, {"ok": True, "paired": paired()})
        if path == "/":
            return self._send(200, "Anton".encode(), "text/plain; charset=utf-8")
        if path == "/g":
            self.send_response(301)
            self.send_header("Location", "/g/")
            self.end_headers()
            return None
        if path.startswith("/g/"):
            name = path[3:] or "index.html"
            file = (WEB / name).resolve()
            if WEB.resolve() not in file.parents or not file.is_file():
                return self._json(404, {"error": "no existe"})
            kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            return self._send(200, file.read_bytes(), kind + ("; charset=utf-8" if kind.startswith("text/") or
                                                              kind.endswith("javascript") else ""))
        if path == "/admin/status" and self._admin():
            return self._json(200, status())
        return self._json(404, {"error": "no existe"})

    def do_POST(self):
        path = urlsplit(self.path).path
        if m := re.fullmatch(r"/g/api/save/([\w-]{10,64})", path):
            try:
                chat, text = group.apply_page(m[1], self._body(), settings.now())
            except group.GroupError as exc:
                return self._json(410, {"error": str(exc)})
            try:
                group.notify(chat, text)
            except bridge.BridgeError as exc:
                log.warning("guardado de la página sin aviso al grupo: %s", exc)
            return self._json(200, {"ok": True})
        if path == "/admin/pair" and self._admin():
            return self._json(200, pair(re.sub(r"\D", "", str(self._body().get("number") or ""))))
        return self._json(404, {"error": "no existe"})


def paired() -> bool:
    return (settings.whatsapp_session() / "creds.json").exists()


def pair(number: str) -> dict:
    """Links the number with an 8-character code typed on its phone (WhatsApp → Dispositivos vinculados → Vincular
    con el número de teléfono). Once linked, the gateway restarts so its WhatsApp starts with that session."""
    if paired():
        return {"paired": True}
    running = _PAIRING.get("proc")
    if running is None or running.poll() is not None:
        if not number:
            return {"error": "falta «number»: el número de Anton con su código de país, sin «+»."}
        session = settings.whatsapp_session()
        session.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(["node", str(settings.PACKAGE / "bridge" / "pair.mjs"), str(session), number],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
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
        text = raw.strip()
        _PAIRING["lines"].append(text)
        if m := re.search(r"\b([0-9A-Z]{4}-[0-9A-Z]{4})\b", text):
            _PAIRING["code"] = m[1]
    if proc.wait() == 0 and paired():
        log.info("WhatsApp vinculado: reinicio el gateway para encenderlo")
        _enable_whatsapp()
        os.kill(os.getpid(), 15)  # s6 starts the gateway again, now with WHATSAPP_ENABLED


def _enable_whatsapp() -> None:
    env = settings.home() / ".env"
    lines = [ln for ln in (env.read_text(encoding="utf-8").splitlines() if env.exists() else [])
             if not ln.startswith("WHATSAPP_ENABLED=")]
    env.write_text("\n".join([*lines, "WHATSAPP_ENABLED=true"]) + "\n", encoding="utf-8")


def status() -> dict:
    with store.connect() as conn:
        groups = []
        for row in conn.execute("SELECT chat, data FROM groups"):
            data = json.loads(row["data"])
            count = conn.execute("SELECT COUNT(*) n FROM messages WHERE chat = ?", (row["chat"],)).fetchone()["n"]
            groups.append({"name": data.get("name"), "messages": count, "mode": data.get("mode"),
                           "roles": [f"{r['title']} ({r['state']})" for r in data.get("roles") or []],
                           "history": data.get("history"), "left": bool(data.get("left_at"))})
        turns = conn.execute("SELECT COUNT(*) n FROM turns").fetchone()["n"]
    logs = {}
    for name in ("errors.log", "agent.log"):
        file = settings.home() / "logs" / name
        if file.exists():
            logs[name] = file.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]
    return {"paired": paired(), "public_url": settings.public_url(), "groups": groups, "pending_turns": turns,
            "logs": logs}
