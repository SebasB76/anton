"""Local stand-ins for what Anton reaches outside its container, used only by the E2E.

FakeWhatsApp stands in for Hermes' WhatsApp bridge (bridge.js plus anton/bridge/*.js, a Baileys client on
localhost): Hermes adopts it as a bridge already running, takes what people write from GET /messages and records
every message it sends (POST /send, /send-poll, /send-url-button…). GET /anton/group/<id> lists a group's
participants with their admin flag, as anton/bridge/groups.js does.

ScriptedLLM stands in for the model's OpenAI-compatible API: a script reads each request and answers with text or
tool calls, streamed or not, as the request asks.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import mimetypes
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit


class _Server:
    def __init__(self, handler_cls):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.httpd.owner = self
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class _Quiet(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, status: int, data) -> None:
        body = json.dumps(data, ensure_ascii=False).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


class FakeWhatsApp(_Server):
    BOT = "593990000000@s.whatsapp.net"
    BOT_LID = "880000000000001@lid"

    def __init__(self, script: Path):
        super().__init__(_WhatsAppHandler)
        self.script = script
        self.inbox: list[dict] = []
        self.sent: list[dict] = []
        self.members: dict[str, set[str]] = {}
        self.admins: dict[str, set[str]] = {}
        self.subjects: dict[str, str] = {}
        self.served = 0  # how many times Hermes polled /messages
        self.lock = threading.Lock()
        self._ids = itertools.count(1)

    def script_hash(self) -> str:
        return hashlib.sha256(self.script.read_bytes()).hexdigest()[:16]

    def _push(self, chat: str, sender: str, group: bool, **fields) -> str:
        message_id = fields.pop("messageId", None) or f"E2E{next(self._ids):06d}"
        with self.lock:
            if group:
                self.members.setdefault(chat, set()).add(sender)
            self.inbox.append({"messageId": message_id, "chatId": chat, "senderId": sender,
                               "senderName": sender.split("@")[0], "chatName": "Grupo" if group else "",
                               "isGroup": group, "body": "", "hasMedia": False, "mediaType": "", "mediaUrls": [],
                               "mentionedIds": [], "botIds": [self.BOT, self.BOT_LID], "timestamp": int(time.time()),
                               "fromMe": False, **fields})
        return message_id

    def say(self, chat: str, sender: str, text: str, *, name: str = "", group: bool = False,
            quote: str | None = None) -> str:
        """A message someone writes; with `quote`, a reply to a message of Anton's with that text."""
        quoted = ({"hasQuotedMessage": True, "quotedMessageId": f"BOT{next(self._ids):06d}", "quotedText": quote,
                   "quotedParticipant": self.BOT, "quotedRemoteJid": chat} if quote else {})
        return self._push(chat, sender, group, body=text, senderName=name or sender.split("@")[0],
                          chatName="Grupo" if group else name, **quoted)

    def document(self, chat: str, sender: str, path: Path, *, name: str = "", group: bool = False) -> str:
        """A file as bridge.js reports it: already in Hermes' document cache, named doc_<hex>_<its name>."""
        return self._push(chat, sender, group, senderName=name, hasMedia=True, mediaType="document",
                          mime=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                          fileName=path.name.split("_", 2)[-1], nativeType="documentMessage", mediaUrls=[str(path)])

    def voice(self, chat: str, sender: str, path: Path, *, name: str = "", group: bool = False) -> str:
        """A voice note as bridge.js reports it: already in Hermes' audio cache, with the bridge's placeholder body."""
        return self._push(chat, sender, group, senderName=name, hasMedia=True, mediaType="ptt", mime="audio/wav",
                          body="[ptt received]", nativeType="audioMessage", mediaUrls=[str(path)])

    def event(self, chat: str, sender: str, kind: str, body: str) -> None:
        """What anton/bridge/groups.js puts on the queue: anton_added, anton_removed or anton_history."""
        self._push(chat, sender, True, messageId=f"anton:{kind}:{next(self._ids)}", body=body, mediaType=kind,
                   senderName="", botIds=[])

    def vote(self, chat: str, sender: str, poll_id: str, option: str) -> None:
        """A vote as bridge.js reports it: the option's text quoting the poll. In a group its sender is the poll's
        author (Anton) and only the tally names the voter."""
        group = chat.endswith("@g.us")
        self._push(chat, self.BOT if group else sender, group, messageId=f"{poll_id}:update:{next(self._ids)}",
                   body=option, mediaType="poll_update", nativeType="pollUpdateMessage",
                   nativeMetadata={"pollUpdate": {"pollId": poll_id, "selectedOptions": [option],
                                                  "aggregation": [{"name": option, "voters": [sender]}]}},
                   quotedMessageId=poll_id, quotedRemoteJid=chat, hasQuotedMessage=True, botIds=[])

    def sent_to(self, chat: str, since: int = 0, paths=("send", "send-url-button")) -> list[dict]:
        with self.lock:
            return [m for m in self.sent[since:] if m.get("chatId") == chat and m["path"] in paths]

    def polls_to(self, chat: str, since: int = 0) -> list[dict]:
        return self.sent_to(chat, since, ("send-poll",))

    def wait_for(self, predicate, timeout: float = 60):
        end = time.time() + timeout
        while time.time() < end:
            found = predicate(self)
            if found:
                return found
            time.sleep(0.2)
        return None


class _WhatsAppHandler(_Quiet):
    def do_GET(self):
        bridge: FakeWhatsApp = self.server.owner
        path = urlsplit(self.path).path
        if path == "/health":
            return self._json(200, {"status": "connected", "scriptHash": bridge.script_hash(),
                                    "sendReadReceipts": False, "queueLength": len(bridge.inbox)})
        if path == "/messages":
            with bridge.lock:
                batch, bridge.inbox = bridge.inbox, []
                bridge.served += 1
            return self._json(200, batch)
        if path.startswith("/anton/group/"):
            chat = unquote(path[len("/anton/group/"):])
            with bridge.lock:
                admins = bridge.admins.get(chat, set())
                inside = sorted(bridge.members.get(chat, set()) | admins)
            return self._json(200, {"subject": bridge.subjects.get(chat, "Grupo"), "participants": [
                {"id": p, "phone": p, "lid": "", "admin": p in admins} for p in inside]})
        if path.startswith("/chat/"):
            chat = unquote(path[len("/chat/"):])
            with bridge.lock:
                inside = sorted(bridge.members.get(chat, set()) | {bridge.BOT})
            return self._json(200, {"name": chat.split("@")[0], "isGroup": chat.endswith("@g.us"),
                                    "participants": inside})
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        bridge: FakeWhatsApp = self.server.owner
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)) or b"{}")
        except ValueError:
            payload = {}
        path = urlsplit(self.path).path.strip("/")
        if path == "send-url-button":
            payload = {**payload, "message": payload.get("text", "")}
        with bridge.lock:
            message_id = f"OUT{len(bridge.sent) + 1:06d}"
            bridge.sent.append({"path": path, **payload, "messageId": message_id})
        return self._json(200, {"success": True, "messageId": message_id})


class ScriptedLLM(_Server):
    """script(request) -> {"content": str} or {"tool_calls": [(name, args), ...]}"""

    def __init__(self, script):
        super().__init__(_LLMHandler)
        self.script = script
        self.requests: list[dict] = []
        self.lock = threading.Lock()


class _LLMHandler(_Quiet):
    def do_GET(self):
        self._json(200, {"object": "list", "data": [{"id": "fake", "object": "model", "owned_by": "e2e"}]})

    def do_POST(self):
        llm: ScriptedLLM = self.server.owner
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._json(404, {"error": {"message": "not found"}})
        with llm.lock:
            llm.requests.append(req)
        try:
            answer = llm.script(req) or {"content": "ok"}
        except Exception as exc:  # a bug in the script shows up in the chat, not as a hang
            answer = {"content": f"[script error: {type(exc).__name__}: {exc}]"}
        calls = [{"id": f"call_{time.time_ns()}_{i}", "type": "function",
                  "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
                 for i, (name, args) in enumerate(answer.get("tool_calls") or [])]
        content = answer.get("content") or ""
        finish = "tool_calls" if calls else "stop"
        usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
        created = int(time.time())
        if not req.get("stream"):
            message = {"role": "assistant", "content": content or ("" if calls else "ok")}
            if calls:
                message["tool_calls"] = calls
            return self._json(200, {"id": "cmpl", "object": "chat.completion", "created": created, "model": "fake",
                                    "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                                    "usage": usage})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        def chunk(delta, finish_reason=None, **extra):
            data = {"id": "cmpl", "object": "chat.completion.chunk", "created": created, "model": "fake",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}], **extra}
            self.wfile.write(f"data: {json.dumps(data, ensure_ascii=False)}\n\n".encode())

        chunk({"role": "assistant", "content": content})
        for i, call in enumerate(calls):
            chunk({"tool_calls": [{"index": i, **call}]})
        chunk({}, finish, usage=usage)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
