from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from tests.e2e.fakes import FakeWhatsApp  # noqa: E402
from tests.e2e.hermes_harness import bundled_locales, find_hermes  # noqa: E402

HERE = Path(__file__).resolve().parent
DATA = HERE / ".data"
KEY_FILE = Path.home() / ".config" / "anton" / "playground.env"
UPSTREAM = "https://api.deepseek.com/v1"
PUBLIC = "https://anton.playground"
MODELS = ["deepseek-flash", "deepseek-chat", "deepseek-reasoner"]
SOULS = {"SOUL": ("SOUL.md", "soul/SOUL.md"), "SKILL": ("skills/anton/SKILL.md", "soul/SKILL.md")}
CAPTAIN = "593970000009@s.whatsapp.net"
PEOPLE = [
    {"id": CAPTAIN, "name": "Tú (capitán)"},
    {"id": "593970000001@s.whatsapp.net", "name": "Marta"},
    {"id": "593970000002@s.whatsapp.net", "name": "Camila"},
    {"id": "593970000003@s.whatsapp.net", "name": "Leo"},
]
GROUPS = [{"id": "120363000000000077@g.us", "subject": "Curso de prueba",
           "admins": [CAPTAIN, "593970000001@s.whatsapp.net"]}]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def api_key() -> str:
    for line in KEY_FILE.read_text().splitlines():
        if line.startswith("DEEPSEEK_API_KEY="):
            return line.split("=", 1)[1].strip()
    raise SystemExit(f"no DEEPSEEK_API_KEY in {KEY_FILE}")


def flatten(content) -> str:
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return content if isinstance(content, str) else ""


class Recorder(ThreadingHTTPServer):
    def __init__(self, key: str):
        super().__init__(("127.0.0.1", 0), ProxyHandler)
        self.key = key
        self.model = MODELS[0]
        self.calls: list[dict] = []
        self.inflight = 0
        self.lock = threading.Lock()
        self.attribute = lambda text: ""
        self.base = f"http://127.0.0.1:{self.server_address[1]}"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def summary(self, call: dict) -> dict:
        return {k: call.get(k) for k in ("id", "chat", "at", "ms", "model", "aux", "usage", "error", "said",
                                         "tool_calls", "content", "soul")}


class ProxyHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": m, "object": "model"} for m in MODELS]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        rec: Recorder = self.server
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if not urlsplit(self.path).path.rstrip("/").endswith("/chat/completions") or "messages" not in req:
            body = b'{"error": {"message": "not found"}}'
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        req["model"] = rec.model
        messages = req.get("messages") or []
        system = "\n".join(flatten(m.get("content")) for m in messages if m.get("role") == "system")
        users = [flatten(m.get("content")) for m in messages if m.get("role") == "user"]
        said = users[-1] if users else ""
        call = {"id": uuid.uuid4().hex[:10], "at": time.time(), "model": rec.model, "aux": "Anton" not in system,
                "chat": rec.attribute(said), "said": said[:400], "request": req, "content": "", "reasoning": "",
                "tool_calls": [], "usage": None, "error": None, "ms": None, "soul": WORLD.soul_version()}
        with rec.lock:
            rec.calls.append(call)
            rec.inflight += 1
        started = time.monotonic()
        upstream = urllib.request.Request(f"{UPSTREAM}/chat/completions", data=json.dumps(req).encode(),
                                          method="POST", headers={"Content-Type": "application/json",
                                                                  "Authorization": f"Bearer {rec.key}"})
        try:
            with urllib.request.urlopen(upstream, timeout=600) as resp:
                self.send_response(resp.status)
                self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json"))
                self.send_header("Cache-Control", "no-cache")
                if req.get("stream"):
                    self.end_headers()
                    calls: dict[int, dict] = {}
                    for raw in resp:
                        self.wfile.write(raw)
                        self.wfile.flush()
                        line = raw.decode(errors="replace").strip()
                        if not line.startswith("data:") or line.endswith("[DONE]"):
                            continue
                        with contextlib.suppress(ValueError):
                            chunk = json.loads(line[5:])
                            for choice in chunk.get("choices") or []:
                                delta = choice.get("delta") or {}
                                call["content"] += delta.get("content") or ""
                                call["reasoning"] += delta.get("reasoning_content") or ""
                                for tc in delta.get("tool_calls") or []:
                                    slot = calls.setdefault(tc.get("index", 0), {"name": "", "arguments": ""})
                                    fn = tc.get("function") or {}
                                    slot["name"] += fn.get("name") or ""
                                    slot["arguments"] += fn.get("arguments") or ""
                            if chunk.get("usage"):
                                call["usage"] = chunk["usage"]
                    call["tool_calls"] = [calls[i] for i in sorted(calls)]
                else:
                    body = resp.read()
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    with contextlib.suppress(ValueError, KeyError, IndexError):
                        data = json.loads(body)
                        message = data["choices"][0]["message"]
                        call["content"] = message.get("content") or ""
                        call["reasoning"] = message.get("reasoning_content") or ""
                        call["tool_calls"] = [{"name": t["function"]["name"], "arguments": t["function"]["arguments"]}
                                              for t in message.get("tool_calls") or []]
                        call["usage"] = data.get("usage")
        except urllib.error.HTTPError as exc:
            body = exc.read()
            call["error"] = f"{exc.code}: {body.decode(errors='replace')[:500]}"
            self.send_response(exc.code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            call["error"] = f"{type(exc).__name__}: {exc}"
            with contextlib.suppress(OSError):
                self.send_error(502)
        finally:
            call["ms"] = int((time.monotonic() - started) * 1000)
            with rec.lock:
                rec.inflight -= 1


class World:
    def __init__(self, recorder: Recorder):
        self.rec = recorder
        self.lock = threading.RLock()
        self.proc: subprocess.Popen | None = None
        self.wa: FakeWhatsApp | None = None
        self.status = "apagado"
        self.log: list[dict] = []
        self.polls: dict[str, dict] = {}
        self.people = [dict(p) for p in PEOPLE]
        self.groups: dict[str, dict] = {}
        self.sent_seen = 0
        self.typing: dict[str, float] = {}
        self.added_at: dict[str, float] = {}
        self.port = 0
        self.root = DATA / "world"
        self.home = self.root / "home" / ".hermes"
        self.replay: dict = {"name": "", "step": 0, "total": 0, "running": False}
        self.hermes = find_hermes(DATA / "probe")
        if not self.hermes:
            raise SystemExit("Hermes is not installed here")
        threading.Thread(target=self._watch, daemon=True).start()

    def soul_version(self) -> str:
        digest = hashlib.sha256()
        for name in SOULS:
            path = self.home / SOULS[name][0]
            digest.update(path.read_bytes() if path.is_file() else b"")
        return digest.hexdigest()[:6]

    def chat_of(self, text: str) -> str:
        for chat, info in self.groups.items():
            if info["subject"] and info["subject"] in text:
                return chat
        for person in self.people:
            if person["id"].split("@")[0] in text:
                return person["id"]
        return self.active

    active = ""

    def _env(self) -> dict:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "ANTON_", "XDG_", "PYTEST_"))}
        env.update({"HOME": str(self.root / "home"), "HERMES_HOME": str(self.home), "PYTHONPATH": str(REPO),
                    "ANTON_CAPTAIN": CAPTAIN.split("@")[0], "ANTON_PUBLIC_URL": PUBLIC, "ANTON_PORT": str(self.port),
                    "ANTON_BRIDGE": self.wa.base, "ANTON_BRIDGE_PORT": self.wa.base.rsplit(":", 1)[1],
                    "ANTON_BRIDGE_SCRIPT": str(self.root / "whatsapp-bridge" / "bridge.js"),
                    "ANTON_ADMIN_KEY_SHA256": hashlib.sha256(secrets.token_hex(16).encode()).hexdigest(),
                    "ANTON_PROVIDER": "playground", "ANTON_MODEL": MODELS[0],
                    "ANTON_AGENT_CALLBACK": f"http://127.0.0.1:{self.port}/agent/callback"})
        if locales := bundled_locales(self.hermes):
            env["HERMES_BUNDLED_LOCALES"] = locales
        return env

    def reset(self) -> None:
        with self.lock:
            self.stop()
            if self.wa:
                self.wa.__exit__(None, None, None)
            shutil.rmtree(self.root, ignore_errors=True)
            stand_in = self.root / "whatsapp-bridge"
            (stand_in / "node_modules").mkdir(parents=True)
            (stand_in / "bridge.js").write_text("// playground: FakeWhatsApp is the bridge\n")
            (stand_in / "package.json").write_text("{}\n")
            (stand_in / "node_modules" / ".hermes-pkg-hash").write_text(hashlib.sha256(b"{}\n").hexdigest()[:16])
            session = self.home / "platforms" / "whatsapp" / "session"
            session.mkdir(parents=True)
            (session / "creds.json").write_text(json.dumps({"me": {
                "id": f"{FakeWhatsApp.BOT.split('@')[0]}:7@s.whatsapp.net",
                "lid": FakeWhatsApp.BOT_LID.replace("@", ":7@")}}))
            self.wa = FakeWhatsApp(stand_in / "bridge.js").__enter__()
            self.port = free_port()
            self.log, self.polls, self.sent_seen = [], {}, 0
            self.people = [dict(p) for p in PEOPLE]
            self.groups = {}
            for g in GROUPS:
                self.add_group(g["subject"], g["id"], g["admins"])
            setup = subprocess.run([sys.executable, "-m", "anton.setup"], env=self._env(), capture_output=True,
                                   text=True, timeout=120, cwd=REPO)
            if setup.returncode != 0:
                self.status = "error en setup"
                raise RuntimeError(setup.stdout + setup.stderr)
            config_file = self.home / "config.yaml"
            config = yaml.safe_load(config_file.read_text())
            config["providers"] = {"playground": {"api": f"{self.rec.base}/v1", "api_key": "playground",
                                                  "discover_models": False, "models": MODELS}}
            config["model"]["context_length"] = 64_000
            config["stt"] = {"enabled": False}
            config_file.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
            self.start()

    def start(self) -> None:
        with self.lock:
            self.status = "arrancando"
            log = (self.root / "gateway.log").open("a")
            self.proc = subprocess.Popen([self.hermes, "gateway", "run"], env=self._env(), cwd=self.root / "home",
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                         start_new_session=True)
            served = self.wa.served
        threading.Thread(target=self._await_ready, args=(served,), daemon=True).start()

    def _await_ready(self, served: int) -> None:
        end = time.time() + 180
        while time.time() < end:
            if self.proc is None or self.proc.poll() is not None:
                self.status = "se cayó (mira el log)"
                return
            if self.wa.served >= served + 2:
                self.status = "listo"
                return
            time.sleep(0.3)
        self.status = "no arrancó (mira el log)"

    def stop(self) -> None:
        with self.lock:
            if self.proc and self.proc.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(self.proc.pid, signal.SIGTERM)
                try:
                    self.proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc = None
            self.status = "apagado"

    def restart(self) -> None:
        self.stop()
        self.start()

    def add_group(self, subject: str, chat: str = "", admins: list[str] | None = None) -> str:
        chat = chat or f"1203630{secrets.randbelow(10**11):011d}@g.us"
        self.groups[chat] = {"subject": subject, "anton": False}
        self.wa.subjects[chat] = subject
        self.wa.admins[chat] = set(admins or [CAPTAIN])
        self.wa.members.setdefault(chat, set()).update(admins or [CAPTAIN])
        return chat

    def add_person(self, name: str) -> str:
        pid = f"5939700{secrets.randbelow(10**5):05d}@s.whatsapp.net"
        self.people.append({"id": pid, "name": name})
        return pid

    def name(self, pid: str) -> str:
        return next((p["name"] for p in self.people if p["id"] == pid), pid.split("@")[0])

    def _entry(self, **fields) -> dict:
        entry = {"seq": len(self.log) + 1, "ts": time.time(), "soul": self.soul_version(), "model": self.rec.model,
                 **fields}
        self.log.append(entry)
        return entry

    def _watch(self) -> None:
        while True:
            time.sleep(0.3)
            wa = self.wa
            if not wa:
                continue
            with wa.lock:
                fresh = wa.sent[self.sent_seen:]
                self.sent_seen = len(wa.sent)
            for m in fresh:
                chat = m.get("chatId", "")
                if m["path"] == "typing":
                    self.typing[chat] = time.time()
                elif m["path"] == "send-poll":
                    self.polls[m["messageId"]] = {"chat": chat, "question": m.get("question", ""),
                                                  "options": m.get("options", []), "votes": {}}
                    self._entry(chat=chat, dir="out", kind="poll", text=m.get("question", ""),
                                options=m.get("options", []), messageId=m["messageId"])
                elif m["path"] == "send-url-button":
                    self._entry(chat=chat, dir="out", kind="page", text=m.get("text", ""),
                                button=m.get("buttonText", ""), url=m.get("url", ""), messageId=m["messageId"])
                elif m["path"] in ("send", "send-media", "edit"):
                    self._entry(chat=chat, dir="out", kind="text", text=m.get("message", "") or m.get("caption", ""),
                                messageId=m["messageId"], path=m["path"])
                else:
                    self._entry(chat=chat, dir="out", kind="other", text=json.dumps(m, ensure_ascii=False)[:600],
                                messageId=m["messageId"])

    def say(self, chat: str, sender: str, text: str, quote: str = "") -> dict:
        self.active = chat
        group = chat.endswith("@g.us")
        msg_id = self.wa.say(chat, sender, text, name=self.name(sender), group=group, quote=quote or None)
        if group:
            with self.wa.lock:
                for item in self.wa.inbox:
                    if item["messageId"] == msg_id:
                        item["chatName"] = self.groups.get(chat, {}).get("subject", "Grupo")
        return self._entry(chat=chat, dir="in", kind="text", sender=sender, name=self.name(sender), text=text,
                           quote=quote, messageId=msg_id)

    def event(self, chat: str, sender: str, kind: str, history: str = "") -> dict:
        self.active = chat
        if kind == "added":
            self.groups[chat]["anton"] = True
            self.added_at[chat] = time.time()
            self.wa.event(chat, sender, "anton_added", "[anton added]")
            return self._entry(chat=chat, dir="in", kind="event", sender=sender, name=self.name(sender),
                               text=f"{self.name(sender)} agregó a Anton")
        if kind == "removed":
            self.groups[chat]["anton"] = False
            self.wa.event(chat, sender, "anton_removed", "[anton removed]")
            return self._entry(chat=chat, dir="in", kind="event", sender=sender, name=self.name(sender),
                               text=f"{self.name(sender)} sacó a Anton")
        wait = 6 - (time.time() - self.added_at.get(chat, 0))
        if wait > 0:
            time.sleep(wait)
        items = self._history_items(history)
        folder = self.home / "anton" / "history"
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / f"{chat.split('@')[0]}-{int(time.time() * 1000)}.json"
        file.write_text(json.dumps(items, ensure_ascii=False))
        self.wa.event(chat, sender, "anton_history", f"[anton history] {file}")
        return self._entry(chat=chat, dir="in", kind="event", sender=sender, name=self.name(sender),
                           text=f"Historial compartido con Anton: {len(items)} mensajes", history=history)

    def _history_items(self, text: str) -> list[dict]:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        now = int(time.time())
        items = []
        for i, line in enumerate(lines):
            who, _, said = line.partition(":")
            if not said:
                who, said = "Alguien", line
            person = next((p for p in self.people if p["name"].lower().startswith(who.strip().lower())), None)
            items.append({"ts": now - (len(lines) - i) * 600, "sender": person["id"] if person else "",
                          "name": who.strip(), "text": said.strip()})
        return items

    def export(self, chat: str, sender: str, text: str, filename: str) -> dict:
        self.active = chat
        folder = self.home / "cache" / "documents"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"doc_{uuid.uuid4().hex[:12]}_{filename or 'Chat de WhatsApp.txt'}"
        path.write_text(text, encoding="utf-8")
        self.wa.document(chat, sender, path, name=self.name(sender), group=chat.endswith("@g.us"))
        return self._entry(chat=chat, dir="in", kind="document", sender=sender, name=self.name(sender),
                           text=f"📎 {path.name.split('_', 2)[-1]} ({len(text.splitlines())} líneas)",
                           filename=filename, content=text)

    def vote(self, poll_id: str, sender: str, option: str) -> dict:
        poll = self.polls[poll_id]
        self.active = poll["chat"]
        poll["votes"][sender] = option
        self.wa.vote(poll["chat"], sender, poll_id, option)
        index = [m["messageId"] for m in self.log if m.get("kind") == "poll" and m["chat"] == poll["chat"]]
        return self._entry(chat=poll["chat"], dir="in", kind="vote", sender=sender, name=self.name(sender),
                           text=f"votó «{option}» en «{poll['question']}»", option=option,
                           poll_index=index.index(poll_id), poll=poll_id)

    def quiet(self, settle: float = 6, timeout: float = 240) -> None:
        end = time.time() + timeout
        last_count, last_change = -1, time.time()
        while time.time() < end:
            count = len(self.log) + len(self.rec.calls)
            if count != last_count:
                last_count, last_change = count, time.time()
            if self.rec.inflight == 0 and time.time() - last_change >= settle:
                return
            time.sleep(0.5)

    def clock(self, minutes: float) -> float:
        shift = self.home / "anton" / "clock-shift"
        total = (float(shift.read_text()) if shift.is_file() else 0) + minutes * 60
        shift.parent.mkdir(parents=True, exist_ok=True)
        shift.write_text(str(total))
        return total

    def clock_shift(self) -> float:
        shift = self.home / "anton" / "clock-shift"
        return float(shift.read_text()) if shift.is_file() else 0

    def memory(self, chat: str) -> dict:
        db = self.home / "anton" / "anton.db"
        if not db.is_file():
            return {}
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT data FROM groups WHERE chat = ?", (chat,)).fetchone()
            rows = lambda sql: [dict(r) for r in conn.execute(sql, (chat,)).fetchall()]  # noqa: E731
            return {
                "group": json.loads(row["data"]) if row else None,
                "people": rows("SELECT id, name, last_at FROM people WHERE chat = ? ORDER BY last_at DESC"),
                "reminders": rows("SELECT text, at, by FROM reminders WHERE chat = ? ORDER BY at"),
                "decisions": rows("SELECT poll, data, at FROM decisions WHERE chat = ? ORDER BY at DESC"),
                "sources": rows("SELECT source, COUNT(*) AS n FROM messages WHERE chat = ? GROUP BY source"),
                "messages": rows("SELECT at, name, text, source FROM messages WHERE chat = ? ORDER BY at DESC LIMIT 40"),
                "turns": rows("SELECT text, expires FROM turns WHERE chat = ?"),
            }
        finally:
            conn.close()

    def inputs(self) -> list[dict]:
        keep = ("chat", "kind", "sender", "text", "quote", "history", "filename", "content", "option", "poll_index")
        out = []
        for m in self.log:
            if m["dir"] != "in":
                continue
            item = {k: m[k] for k in keep if k in m}
            if m["kind"] == "event":
                item["event"] = "history" if "history" in m else ("added" if "agregó" in m["text"] else "removed")
            out.append(item)
        return out

    def run_scenario(self, name: str, steps: list[dict], world: dict) -> None:
        self.replay = {"name": name, "step": 0, "total": len(steps), "running": True}
        try:
            self.reset()
            for p in world.get("people", []):
                if all(p["id"] != q["id"] for q in self.people):
                    self.people.append(p)
            for chat, g in world.get("groups", {}).items():
                if chat not in self.groups:
                    self.add_group(g["subject"], chat, g.get("admins"))
                self.wa.admins[chat] = set(g.get("admins") or [CAPTAIN])
            while self.status == "arrancando":
                time.sleep(0.5)
            for i, step in enumerate(steps, 1):
                self.replay["step"] = i
                kind = step["kind"]
                if kind == "text":
                    self.say(step["chat"], step["sender"], step["text"], step.get("quote", ""))
                elif kind == "event":
                    self.event(step["chat"], step["sender"], step["event"], step.get("history", ""))
                elif kind == "document":
                    self.export(step["chat"], step["sender"], step.get("content", ""), step.get("filename", ""))
                elif kind == "vote":
                    end = time.time() + 120
                    polls = []
                    while time.time() < end:
                        polls = [m["messageId"] for m in self.log if m.get("kind") == "poll"
                                 and m["chat"] == step["chat"]]
                        if len(polls) > step.get("poll_index", 0):
                            break
                        time.sleep(0.5)
                    if len(polls) > step.get("poll_index", 0):
                        self.vote(polls[step.get("poll_index", 0)], step["sender"], step["option"])
                self.quiet()
        finally:
            self.replay["running"] = False

    def world_snapshot(self) -> dict:
        return {"people": self.people, "groups": {c: {"subject": g["subject"], "admins": sorted(self.wa.admins.get(c, []))}
                                                  for c, g in self.groups.items()}}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "escenario"


class UI(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status: int = 200) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _body(self) -> dict:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        return json.loads(raw or b"{}")

    def do_GET(self):
        url = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        w = WORLD
        if url.path == "/":
            return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if url.path == "/api/state":
            since = int(q.get("since", 0))
            calls = [w.rec.summary(c) for c in w.rec.calls]
            return self._json({
                "status": w.status, "replay": w.replay, "log": w.log[since:], "polls": w.polls,
                "people": w.people, "captain": CAPTAIN,
                "groups": {c: {**g, "admins": sorted(w.wa.admins.get(c, []))} for c, g in w.groups.items()},
                "calls": calls, "inflight": w.rec.inflight,
                "typing": [c for c, t in w.typing.items() if time.time() - t < 8], "model": w.rec.model, "models": MODELS,
                "soul": w.soul_version(), "clock": w.clock_shift(),
                "anton": f"http://127.0.0.1:{w.port}", "public": PUBLIC})
        if url.path.startswith("/api/call/"):
            call = next((c for c in w.rec.calls if c["id"] == url.path.rsplit("/", 1)[1]), None)
            return self._json(call or {}, 200 if call else 404)
        if url.path == "/api/memory":
            return self._json(w.memory(q.get("chat", "")))
        if url.path == "/api/soul":
            return self._json({name: (w.home / home_path).read_text() if (w.home / home_path).is_file() else ""
                               for name, (home_path, _) in SOULS.items()} | {"version": w.soul_version()})
        if url.path == "/api/scenarios":
            folder = DATA / "scenarios"
            items = []
            for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
                data = json.loads(f.read_text())
                items.append({"slug": f.stem, "name": data["name"], "steps": len(data["steps"]),
                              "saved": data.get("saved")})
            return self._json(items)
        if url.path == "/api/feedback":
            file = DATA / "feedback.jsonl"
            lines = file.read_text().splitlines() if file.is_file() else []
            return self._json([json.loads(line) for line in lines])
        if url.path == "/api/log":
            file = w.root / "gateway.log"
            text = file.read_text(errors="replace") if file.is_file() else ""
            return self._send(200, "\n".join(text.splitlines()[-200:]).encode(), "text/plain; charset=utf-8")
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlsplit(self.path).path
        w = WORLD
        b = self._body()
        try:
            if path == "/api/say":
                return self._json(w.say(b["chat"], b["sender"], b["text"], b.get("quote", "")))
            if path == "/api/event":
                return self._json(w.event(b["chat"], b["sender"], b["kind"], b.get("history", "")))
            if path == "/api/export":
                return self._json(w.export(b["chat"], b["sender"], b["text"], b.get("filename", "")))
            if path == "/api/vote":
                return self._json(w.vote(b["poll"], b["sender"], b["option"]))
            if path == "/api/retry":
                last = next((m for m in reversed(w.log) if m["dir"] == "in" and m["chat"] == b["chat"]
                             and m["kind"] == "text"), None)
                if not last:
                    return self._json({"error": "no hay nada que repetir en este chat"}, 400)
                return self._json(w.say(last["chat"], last["sender"], last["text"], last.get("quote", "")))
            if path == "/api/group":
                return self._json({"chat": w.add_group(b["subject"], admins=[CAPTAIN])})
            if path == "/api/person":
                return self._json({"id": w.add_person(b["name"])})
            if path == "/api/admin":
                admins = w.wa.admins.setdefault(b["chat"], set())
                (admins.add if b["admin"] else admins.discard)(b["person"])
                w.wa.members.setdefault(b["chat"], set()).add(b["person"])
                return self._json({"admins": sorted(admins)})
            if path == "/api/model":
                if b["model"] not in MODELS:
                    return self._json({"error": "modelo desconocido"}, 400)
                w.rec.model = b["model"]
                return self._json({"model": w.rec.model})
            if path == "/api/clock":
                return self._json({"clock": w.clock(float(b["minutes"]))})
            if path == "/api/soul":
                for name, (home_path, _) in SOULS.items():
                    if name in b:
                        (w.home / home_path).write_text(b[name])
                threading.Thread(target=w.restart, daemon=True).start()
                return self._json({"version": w.soul_version()})
            if path == "/api/soul/save":
                for name, (home_path, repo_path) in SOULS.items():
                    shutil.copyfile(w.home / home_path, REPO / "anton" / repo_path)
                return self._json({"saved": [r for _, r in SOULS.values()]})
            if path == "/api/soul/revert":
                for name, (home_path, repo_path) in SOULS.items():
                    shutil.copyfile(REPO / "anton" / repo_path, w.home / home_path)
                threading.Thread(target=w.restart, daemon=True).start()
                return self._json({"version": w.soul_version()})
            if path == "/api/feedback":
                entry = next(m for m in w.log if m["seq"] == b["seq"])
                before = [m for m in w.log if m["chat"] == entry["chat"] and m["seq"] < entry["seq"]][-6:]
                record = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rating": b["rating"],
                          "note": b.get("note", ""), "soul": entry.get("soul"), "model": entry.get("model"),
                          "chat": w.groups.get(entry["chat"], {}).get("subject") or w.name(entry["chat"]),
                          "anton": entry.get("text"),
                          "context": [f"{m.get('name') or 'Anton'}: {m.get('text')}" for m in before]}
                DATA.mkdir(parents=True, exist_ok=True)
                with (DATA / "feedback.jsonl").open("a") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
                entry["feedback"] = {"rating": b["rating"], "note": b.get("note", "")}
                return self._json(record)
            if path == "/api/scenario/save":
                folder = DATA / "scenarios"
                folder.mkdir(parents=True, exist_ok=True)
                data = {"name": b["name"], "saved": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "world": w.world_snapshot(), "steps": w.inputs()}
                (folder / f"{slug(b['name'])}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
                return self._json({"slug": slug(b["name"]), "steps": len(data["steps"])})
            if path == "/api/scenario/run":
                data = json.loads((DATA / "scenarios" / f"{slug(b['slug'])}.json").read_text())
                threading.Thread(target=w.run_scenario, args=(data["name"], data["steps"], data.get("world", {})),
                                 daemon=True).start()
                return self._json({"running": data["name"]})
            if path == "/api/reset":
                threading.Thread(target=w.reset, daemon=True).start()
                return self._json({"ok": True})
            if path == "/api/restart":
                threading.Thread(target=w.restart, daemon=True).start()
                return self._json({"ok": True})
        except (KeyError, ValueError, StopIteration, OSError) as exc:
            return self._json({"error": f"{type(exc).__name__}: {exc}"}, 400)
        return self._json({"error": "not found"}, 404)


def main() -> None:
    parser = argparse.ArgumentParser(description="Anton playground: the real gateway on a fake WhatsApp")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    global WORLD
    recorder = Recorder(api_key())
    WORLD = World(recorder)
    recorder.attribute = WORLD.chat_of
    threading.Thread(target=WORLD.reset, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), UI)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Anton playground: {url}", flush=True)
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, (url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        WORLD.stop()


WORLD: World

if __name__ == "__main__":
    main()
