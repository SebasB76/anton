"""Local stand-ins for what Anton reaches outside its container, used only by the E2E.

FakeWhatsApp stands in for Hermes' WhatsApp bridge (bridge.js plus anton/bridge/*.js, a Baileys client on
localhost): Hermes starts BRIDGE_JS as its bridge, which proves the session's token and hands every call to
FakeWhatsApp. It gives Hermes what people write on GET /messages, held as anton/bridge/long_poll.js does, and records every message it sends (POST /send, /send-poll, /send-url-button…). GET /anton/group/<id> lists a group's
participants with their admin flag, as anton/bridge/groups.js does.

ScriptedLLM stands in for the model's OpenAI-compatible API: a script reads each request and answers with text or
tool calls, streamed or not, as the request asks.

FakeT3 stands in for a person's T3 Code reached over T3 Connect (OAuth and its MCP endpoint).

FakeX stands in for the two free readers of X: FxTwitter (GET /2/profile/<handle>/statuses) and vxTwitter
(GET /<handle>?with_tweets=true, any letter case). `down` holds the ones that fail.

FakeGitHub stands in for GitHub's REST API as one account sees it: a private repo is a 404 until its invitation is
accepted.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
import mimetypes
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit


LONG_POLL = Path(__file__).resolve().parents[2] / "anton" / "bridge" / "long_poll.js"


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


BRIDGE_JS = """const http = require('node:http');
const { createHmac } = require('node:crypto');
const whatsapp = '%s';
const queue = [];
const held = import('%s').then(({ waitForMessages }) => waitForMessages(queue));
async function receive() {
  try {
    for (const message of await (await fetch(whatsapp + '/inbox')).json()) queue.push(message);
  } catch {}
  setTimeout(receive, 50);
}
held.then(receive);
const port = Number(process.argv[process.argv.indexOf('--port') + 1]);
const token = process.env.HERMES_WHATSAPP_BRIDGE_TOKEN || '';
http.createServer((req, res) => {
  if (req.url === '/auth-proof') {
    const authProof = createHmac('sha256', token).update(req.headers['x-hermes-bridge-challenge'] || '').digest('hex');
    res.setHeader('Content-Type', 'application/json');
    return res.end(JSON.stringify({ authProof }));
  }
  if (req.url === '/messages') {
    fetch(whatsapp + '/polled').catch(() => {});
    return held.then((hold) => hold(req, res, () => {
      res.setHeader('Content-Type', 'application/json');
      res.end(JSON.stringify(queue.splice(0)));
    }));
  }
  const call = http.request(whatsapp + req.url, { method: req.method, headers: req.headers }, (answer) => {
    res.writeHead(answer.statusCode, answer.headers);
    answer.pipe(res);
  });
  call.on('error', () => res.writeHead(502).end());
  return req.pipe(call);
}).listen(port, '127.0.0.1');
"""


class FakeWhatsApp(_Server):
    BOT = "593990000000@s.whatsapp.net"
    BOT_LID = "880000000000001@lid"

    def __init__(self, script: Path):
        super().__init__(_WhatsAppHandler)
        self.script = script
        script.write_text(BRIDGE_JS % (self.base, LONG_POLL.as_uri()))
        self.inbox: list[dict] = []
        self.sent: list[dict] = []
        self.members: dict[str, set[str]] = {}
        self.admins: dict[str, set[str]] = {}
        self.subjects: dict[str, str] = {}
        self.descriptions: dict[str, str] = {}
        self.group_flags: dict[str, dict] = {}
        self.refusal: dict | None = None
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
            quote: str | None = None, reply_to: tuple[str, str, str] | None = None) -> str:
        """A message someone writes; with `quote`, a reply to a message of Anton's with that text; with `reply_to`, a
        reply to the message (id, author, text)."""
        quoted = ({"hasQuotedMessage": True, "quotedMessageId": reply_to[0], "quotedParticipant": reply_to[1],
                   "quotedText": reply_to[2], "quotedRemoteJid": None} if reply_to else
                  {"hasQuotedMessage": True, "quotedMessageId": f"BOT{next(self._ids):06d}", "quotedText": quote,
                   "quotedParticipant": self.BOT, "quotedRemoteJid": chat} if quote else {})
        return self._push(chat, sender, group, body=text, senderName=name or sender.split("@")[0],
                          chatName="Grupo" if group else name, **quoted)

    def document(self, chat: str, sender: str, path: Path, *, name: str = "", group: bool = False) -> str:
        """A file as bridge.js reports it: already in Hermes' document cache, named doc_<hex>_<its name>."""
        return self._push(chat, sender, group, senderName=name, hasMedia=True, mediaType="document",
                          mime=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                          fileName=path.name.split("_", 2)[-1], nativeType="documentMessage", mediaUrls=[str(path)])

    def voice(self, chat: str, sender: str, path: Path, *, name: str = "", group: bool = False,
              kind: str = "ptt") -> str:
        """A voice note as bridge.js reports it: already in Hermes' audio cache, with the bridge's placeholder body."""
        return self._push(chat, sender, group, senderName=name, hasMedia=True, mediaType=kind, mime="audio/ogg",
                          body=f"[{kind} received]", nativeType="audioMessage", mediaUrls=[str(path)])

    def image(self, chat: str, sender: str, path: Path, *, name: str = "", caption: str = "") -> str:
        return self._push(chat, sender, True, senderName=name, hasMedia=True, mediaType="image", mime="image/png",
                          body=caption or "[image received]", nativeType="imageMessage", mediaUrls=[str(path)])

    def about_voice(self, chat: str, sender: str, text: str, author: str, voice_id: str, path: Path, *,
                    name: str = "") -> str:
        return self._push(chat, sender, True, body=text, senderName=name, hasQuotedMessage=True,
                          quotedMessageId=voice_id, quotedText="sent a voice message", quotedParticipant=author,
                          quotedRemoteJid=chat, quotedMediaUrls=[str(path)], quotedMediaType="ptt")

    def event(self, chat: str, sender: str, kind: str, body: str) -> None:
        """What anton/bridge/groups.js puts on the queue: anton_added, anton_removed, anton_admins or anton_history."""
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
        if path == "/inbox":
            with bridge.lock:
                batch, bridge.inbox = bridge.inbox, []
            return self._json(200, batch)
        if path == "/polled":
            with bridge.lock:
                bridge.served += 1
            return self._json(200, {})
        if path.startswith("/anton/group/"):
            chat = unquote(path[len("/anton/group/"):])
            with bridge.lock:
                admins = bridge.admins.get(chat, set())
                inside = sorted((bridge.members.get(chat, set()) | admins) - {bridge.BOT})
                flags = bridge.group_flags.get(chat) or {}
                desc = bridge.descriptions.get(chat, "")
            return self._json(200, {
                "subject": bridge.subjects.get(chat, "Grupo"),
                "description": desc,
                "isCommunity": bool(flags.get("isCommunity")),
                "isCommunityAnnounce": bool(flags.get("isCommunityAnnounce")),
                "announce": bool(flags.get("announce")),
                "participants": [
                    {"id": p, "phone": p, "lid": "", "admin": p in admins} for p in inside] + [
                    {"id": bridge.BOT_LID, "phone": bridge.BOT, "lid": bridge.BOT_LID, "admin": bridge.BOT in admins}],
            })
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
            refusal = bridge.refusal if path == "anton/moderate" else None
        return self._json(200, {"success": False, **refusal} if refusal else {"success": True, "messageId": message_id})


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


class FakeT3(_Server):
    TOKEN = "t3-e2e-token"

    def __init__(self, label: str):
        super().__init__(_T3Handler)
        self.label = label
        self.challenges: dict[str, str] = {}
        self.calls: list[tuple[str, dict]] = []
        self.revoked: list[str] = []
        self.down = False
        self.threads: dict[str, dict] = {}
        self.sessions: set[str] = set()
        self.lock = threading.Lock()

    def ask(self, thread: str, question: str) -> None:
        with self.lock:
            self.threads[thread].update(status="waiting", question=question)

    def finish(self, thread: str, text: str) -> None:
        with self.lock:
            t = self.threads[thread]
            t["items"].append({"type": "assistant_message", "text": text, "runId": t["run"],
                               "position": len(t["items"]), "itemId": f"item-{len(t['items'])}"})
            t.update(status="completed", question=None, ended=datetime.now(timezone.utc).isoformat())

    def crash(self, thread: str, progress: str, reason: str) -> None:
        self.finish(thread, progress)
        with self.lock:
            self.threads[thread].update(status="failed", error=reason)

    def go_on_in_t3(self, thread: str, said: str, answer: str) -> None:
        """The owner writes in T3 Code itself and the thread answers there."""
        with self.lock:
            self._more(self.threads[thread], said)
        self.finish(thread, answer)

    def _more(self, t: dict, text: str) -> None:
        if t["status"] not in ("running", "waiting"):
            t["runs"] += 1
            t["run"] = f"run-{t['runs']}"
        t.update(status="running", question=None, error="")
        t["items"].append({"type": "user_message", "text": text, "runId": t["run"], "position": len(t["items"])})


class _T3Handler(_Quiet):
    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))

    def do_GET(self):
        t3: FakeT3 = self.server.owner
        url = urlsplit(self.path)
        if t3.down:
            return self._json(530, {"error": "tunnel"})
        if url.path == "/.well-known/oauth-authorization-server":
            return self._json(200, {"issuer": t3.base, "authorization_endpoint": f"{t3.base}/oauth/mcp/authorize",
                                    "token_endpoint": f"{t3.base}/oauth/mcp/token",
                                    "registration_endpoint": f"{t3.base}/oauth/mcp/register",
                                    "revocation_endpoint": f"{t3.base}/oauth/mcp/revoke",
                                    "code_challenge_methods_supported": ["S256"]})
        if url.path == "/oauth/mcp/authorize":
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            code = f"code-{next(_T3_IDS)}"
            t3.challenges[code] = q["code_challenge"]
            self.send_response(302)
            self.send_header("Location", f"{q['redirect_uri']}?{urlencode({'code': code, 'state': q['state']})}")
            self.end_headers()
            return None
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        t3: FakeT3 = self.server.owner
        path = urlsplit(self.path).path
        if t3.down:
            self._body()
            return self._json(530, {"error": "tunnel"})
        if path == "/oauth/mcp/register":
            return self._json(201, {"client_id": "client-anton", **json.loads(self._body())})
        if path == "/oauth/mcp/token":
            form = {k: v[0] for k, v in parse_qs(self._body().decode()).items()}
            want = t3.challenges.pop(form.get("code", ""), None)
            given = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
            if not want or given.decode().rstrip("=") != want:
                return self._json(400, {"error": "invalid_grant"})
            return self._json(200, {"access_token": FakeT3.TOKEN, "token_type": "Bearer"})
        if path == "/oauth/mcp/revoke":
            t3.revoked.append(parse_qs(self._body().decode()).get("token", [""])[0])
            return self._json(200, {})
        if path != "/mcp":
            return self._json(404, {"error": "not found"})
        if self.headers.get("Authorization") != f"Bearer {FakeT3.TOKEN}" or FakeT3.TOKEN in t3.revoked:
            return self._json(401, {"error": "invalid_mcp_credential"})
        msg = json.loads(self._body())
        if msg.get("method") == "initialize":
            session = f"s{next(_T3_IDS)}"
            t3.sessions.add(session)
            return self._answer(msg, {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}, session)
        if self.headers.get("Mcp-Session-Id") not in t3.sessions:
            return self._json(404, {"error": "no session"})
        if "id" not in msg:
            self.send_response(202)
            self.end_headers()
            return None
        name, args = msg["params"]["name"], msg["params"]["arguments"]
        with t3.lock:
            t3.calls.append((name, args))
            result = self._tool(t3, name, args)
        return self._answer(msg, {"content": [{"type": "text", "text": json.dumps(result)}]},
                            stream=name == "t3_thread_read")

    def do_DELETE(self):
        t3: FakeT3 = self.server.owner
        if t3.down:
            return self._json(530, {"error": "tunnel"})
        if urlsplit(self.path).path != "/mcp" or self.headers.get("Authorization") != f"Bearer {FakeT3.TOKEN}":
            return self._json(404, {"error": "not found"})
        t3.sessions.discard(self.headers.get("Mcp-Session-Id"))
        self.send_response(204)
        self.end_headers()
        return None

    def _tool(self, t3: FakeT3, name: str, args: dict) -> dict:
        if name == "t3_environment_read":
            return {"environmentId": f"env-{t3.label}", "label": t3.label}
        if name == "t3_project_list":
            return {"projects": [{"projectId": "p-paseo", "title": "paseo-web"}]}
        if name == "t3_thread_launch":
            thread = f"thread-{next(_T3_IDS)}"
            t3.threads[thread] = {"status": "running", "run": "run-1", "runs": 1, "question": None, "items": [
                {"type": "user_message", "text": args["message"], "runId": "run-1", "position": 0}]}
            return {"threadId": thread, "link": f"[{args['title']}](t3-thread://v2/env/{thread})", "status": "preparing"}
        t = t3.threads[args["threadId"]]
        if name == "t3_thread_send":
            t3._more(t, args["message"])
            return {"sequence": len(t["items"])}
        if name == "t3_pending_request":
            return {"requestId": "q1", "questions": [{"id": "color", "header": "Color", "question": t["question"],
                                                      "options": [{"label": "Azul", "description": ""},
                                                                  {"label": "Verde", "description": ""}]}]}
        if args.get("view") == "activity":
            return {"items": [{"type": "error", "text": t["error"], "runId": t["run"]}] if t.get("error") else []}
        waiting = t["question"] is not None
        offset, size = args.get("textOffset", 0), args.get("maxCharsPerItem", 500)
        items = [self._cut(i, offset, size) for i in t["items"] if args.get("itemId") in (None, i.get("itemId"))]
        return {"thread": {"threadId": args["threadId"], "status": t["status"], "latestRunId": t["run"],
                           "pendingRequestCount": int(waiting), **({"pendingQuestionRequestIds": ["q1"]} if waiting
                                                                   else {})},
                "recentRuns": [{"runId": t["run"], "completedAt": t.get("ended")}],
                "items": list(reversed(items))}

    def _cut(self, item: dict, offset: int, size: int) -> dict:
        units = item["text"].encode("utf-16-le")
        cut = len(units) > 2 * (offset + size)
        text = units[2 * offset:2 * (offset + size)].decode("utf-16-le", "surrogatepass")
        return {**item, "text": text, "textTruncated": cut, **({"nextTextOffset": offset + size} if cut else {})}

    def _answer(self, msg: dict, result: dict, session: str = "", stream: bool = False) -> None:
        body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        raw = f"event: message\ndata: {body}\n\n".encode() if stream else body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        if session:
            self.send_header("Mcp-Session-Id", session)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


_T3_IDS = itertools.count(1)


class FakeGroq(_Server):
    def __init__(self):
        super().__init__(_GroqHandler)
        self.says = ""
        self.down = False
        self.uploads: list[dict] = []


class _GroqHandler(_Quiet):
    def do_POST(self):
        groq: FakeGroq = self.server.owner
        body = self.rfile.read(int(self.headers["Content-Length"]))
        groq.uploads.append({"path": self.path, "key": self.headers["Authorization"], "body": body})
        if groq.down:
            return self._json(429, {"error": {"message": "Rate limit reached"}})
        return self._json(200, {"text": groq.says, "language": "Spanish", "segments": [
            {"text": f" {groq.says}", "no_speech_prob": 0.01, "avg_logprob": -0.2},
            {"text": " Gracias por ver.", "no_speech_prob": 0.95, "avg_logprob": -1.4}]})


_INVITATION_IDS = itertools.count(1)


class FakeGitHub(_Server):
    TOKEN, LOGIN = "e2e-github", "anton-bot"

    def __init__(self):
        super().__init__(_GitHubHandler)
        self.repos: dict[str, dict] = {}
        self.invitations: dict[int, str] = {}
        self.calls: list[tuple[str, str]] = []

    def repo(self, name: str, files: dict[str, dict[str, str]], *, private: bool = True, pulls: dict | None = None) -> None:
        self.repos[name.lower()] = {"id": len(self.repos) + 1, "full_name": name, "private": private, "files": files,
                                    "pulls": pulls or {}, "joined": not private}

    def invite(self, name: str) -> None:
        self.invitations[next(_INVITATION_IDS)] = name


class _GitHubHandler(_Quiet):
    def _known(self) -> bool:
        gh: FakeGitHub = self.server.owner
        gh.calls.append((self.command, self.path))
        return self.headers.get("Authorization") == f"Bearer {gh.TOKEN}"

    def do_PATCH(self):
        gh: FakeGitHub = self.server.owner
        name = gh.invitations.pop(int(self.path.rsplit("/", 1)[1]), "") if self._known() else ""
        if not name:
            return self._json(404, {"message": "Not Found"})
        gh.repos[name.lower()]["joined"] = True
        self.send_response(204)
        self.end_headers()
        return None

    def do_GET(self):
        gh: FakeGitHub = self.server.owner
        if not self._known():
            return self._json(401, {"message": "Bad credentials"})
        url = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        parts = unquote(url.path).strip("/").split("/")
        if parts == ["user"]:
            return self._json(200, {"login": gh.LOGIN})
        if parts == ["user", "repository_invitations"]:
            return self._json(200, [{"id": i, "expired": False, "repository": {"full_name": n}}
                                    for i, n in gh.invitations.items()])
        if parts[0] == "orgs":
            seen = [r for r in gh.repos.values() if r["joined"] and r["full_name"].lower().startswith(f"{parts[1].lower()}/")]
            if not seen:
                return self._json(404, {"message": "Not Found"})
            return self._json(200, [{"full_name": r["full_name"]} for r in seen] if parts[2:] == ["repos"]
                              else {"login": seen[0]["full_name"].split("/")[0]})
        repo = gh.repos.get("/".join(parts[1:3]).lower())
        if parts[0] != "repos" or not repo or not repo["joined"]:
            return self._json(404, {"message": "Not Found"})
        found = self._read(repo, parts[3:], query)
        return self._json(200 if found is not None else 404, found if found is not None else {"message": "Not Found"})

    def _read(self, repo: dict, rest: list[str], query: dict):
        if not rest:
            return {"id": repo["id"], "full_name": repo["full_name"], "private": repo["private"], "description": "Prueba",
                    "default_branch": "main", "pushed_at": "2026-12-20T10:00:00Z"}
        if rest[:2] == ["git", "trees"]:
            return {"truncated": False, "tree": [{"path": p, "type": "blob"} for p in repo["files"][rest[2]]]}
        if rest == ["issues"]:
            return [{"number": n, "title": p["title"], "user": {"login": "angel"}, "pull_request": {"url": ""}}
                    for n, p in repo["pulls"].items()]
        if rest == ["pulls"]:
            return [{"number": n, "title": p["title"], "user": {"login": "angel"}, "merged_at": p.get("merged_at")}
                    for n, p in repo["pulls"].items()]
        if rest[0] == "contents":
            path = "/".join(rest[1:])
            text = repo["files"].get(query.get("ref", "main"), {}).get(path)
            return None if text is None else {"type": "file", "path": path, "encoding": "base64", "size": len(text),
                                              "content": base64.encodebytes(text.encode()).decode()}
        if rest[0] in ("pulls", "issues") and (pull := repo["pulls"].get(int(rest[1]))):
            if len(rest) == 2:
                return {"title": pull["title"], "body": pull["body"], "state": "open", "user": {"login": "angel"},
                        "head": {"ref": "audit"}, "base": {"ref": "main"}, "changed_files": len(pull["files"]),
                        "additions": 3, "deletions": 0}
            return {"files": pull["files"], "comments": pull["comments"] if rest[0] == "issues" else [],
                    "reviews": []}.get(rest[2])
        return None


class FakeX(_Server):
    def __init__(self):
        super().__init__(_XHandler)
        self.accounts: dict[str, list[dict]] = {}
        self.older: dict[str, str] = {}
        self.down: set[str] = set()
        self.reads: list[str] = []

    def post(self, handle: str, post_id: int, text: str, reply_to: str = "", parent: str = "") -> None:
        self.accounts.setdefault(handle, []).insert(0, {"id": str(post_id), "text": text, "at": int(time.time()),
                                                        "reply_to": reply_to, "parent": parent})


class _XHandler(_Quiet):
    def do_GET(self):
        x: FakeX = self.server.owner
        url = urlsplit(self.path)
        parts = url.path.strip("/").split("/")
        source = "fx" if parts[0] == "2" else "vx"
        if parts[1:2] == ["status"]:
            text = x.older.get(parts[2])
            if source in x.down or text is None:
                return self._json(404, {"code": 404})
            return self._json(200, {"status": {"text": text}} if source == "fx" else {"text": text})
        x.reads.append(source)
        handle = (parts[2] if source == "fx" and len(parts) == 4 else parts[0]).lower()
        if source in x.down or handle not in x.accounts:
            return self._json(404, {"code": 404, "message": "User not found"})
        found = x.accounts[handle][:20]
        if source == "fx":
            return self._json(200, {"code": 200, "cursor": {}, "results": [
                {"id": p["id"], "text": p["text"], "url": f"https://x.com/{handle}/status/{p['id']}",
                 "created_timestamp": p["at"], "author": {"screen_name": handle}, "quote": None,
                 "replying_to": {"screen_name": p["reply_to"], "status": p["parent"]} if p["reply_to"] else None} for p in found]})
        return self._json(200, {"screen_name": handle, "latest_tweets": [
            {"tweetID": p["id"], "text": p["text"], "tweetURL": f"https://twitter.com/{handle}/status/{p['id']}",
             "date_epoch": p["at"], "user_screen_name": handle, "retweetURL": None,
             "replyingTo": p["reply_to"] or None, "replyingToID": p["parent"] or None} for p in found]})
