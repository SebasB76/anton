from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA = json.loads(Path(__file__).with_name("cases.json").read_text("utf-8"))
NOW = datetime.fromisoformat(DATA["now"])
GROUP = "120363000000000001@g.us"
PARALLEL = 4
CLAUDE = ["claude", "-p", "--output-format", "json", "--tools", "", "--allowedTools", "mcp__anton", "--max-turns", "10",
          "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands", "--no-chrome"]


def number(name: str) -> str:
    return f"59397{sum(ord(c) * 131 ** i for i, c in enumerate(name)) % 10 ** 7:07d}"


def chat_of(case: dict) -> str:
    return f"{number(case['from'])}@s.whatsapp.net" if case.get("private") else GROUP


def load_anton(case: dict, tree: str, home: str):
    os.environ.update({
        "HERMES_HOME": home, "ANTON_PUBLIC_URL": "https://anton.example", "ANTON_CAPTAIN": number("Capi"),
        "ANTON_GITHUB_TOKEN": "invented", "ANTON_GITHUB_API": "http://127.0.0.1:9", "ANTON_X_API": "http://127.0.0.1:9"})
    session = {"HERMES_SESSION_PLATFORM": "whatsapp", "HERMES_SESSION_CHAT_ID": chat_of(case),
               "HERMES_SESSION_USER_NAME": case["from"], "HERMES_SESSION_USER_ID": number(case["from"]),
               "HERMES_SESSION_MESSAGE_ID": "asked"}
    stand_in = types.ModuleType("gateway.session_context")
    stand_in.get_session_env = lambda name, default="": session.get(name, default)
    sys.modules.update({"gateway": types.ModuleType("gateway"), "gateway.session_context": stand_in})
    sys.path.insert(0, tree)
    from anton import bridge, hooks, settings, store, tools
    settings.now = lambda: NOW
    bridge.send = lambda *_, **__: ["sent"]
    bridge._call = lambda method, *_, **__: {} if method == "GET" else {"messageId": "sent"}
    registered = {}
    tools.register(types.SimpleNamespace(register_tool=lambda name, schema, handler, **_:
                                         registered.update({name: (schema, handler)})))
    return hooks, store, registered


def insert(conn, table: str, row: dict) -> None:
    columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    known = {k: number(v[1:]) if str(v).startswith("@") else v for k, v in row.items() if k in columns}
    if known:
        conn.execute(f"INSERT INTO {table}({', '.join(known)}) VALUES ({', '.join('?' * len(known))})", list(known.values()))


def seed(store, case: dict) -> None:
    room, chat = {**DATA["groups"][case["group"]], **case.get("changes", {})}, chat_of(case)
    admins = room["admins"]
    said = [(GROUP, name, f"hola, soy {name}") for name in room["people"]] + [(GROUP, *m) for m in case.get("said", [])]
    said += [(chat, *m) for m in case.get("before", [])]
    said += [(chat, case["from"], case["message"])] if "message" in case else []
    with store.connect() as conn:
        store.save(conn, GROUP, {
            "name": room["name"], "brain": room["brain"], "mode": "normal", "goals": [], "added_by": [number(admins[0])],
            "roles": [{"title": t, "state": "activo", "note": ""} for t in room["roles"]],
            "participants": [{"ids": [number(n)], "admin": n in admins} for n in [*room["people"], *room.get("silent", [])]],
            "admins": {"ids": [number(n) for n in admins], "anton": False, "at": store.iso(NOW)}})
        for index, (where, name, text) in enumerate(said, 1):
            anton = name == "Anton"
            store.add_message(conn, where, NOW - timedelta(minutes=2 * (len(said) - index)), text, name=name,
                              sender="anton" if anton else number(name), source="anton" if anton else "live",
                              key="asked" if index == len(said) and "message" in case else None)
        for table, rows in case.get("tables", {}).items():
            for row in rows:
                insert(conn, table, {"chat": chat, "at": store.iso(NOW - timedelta(hours=1)), **row})


def turn(case: dict, hooks) -> str:
    if "template" in case:
        module, name = case["template"].split(".")
        message = getattr(sys.modules[f"anton.{module}"], name).format(**case["fields"])
    else:
        message = case["message"] if case.get("private") else f"{hooks.HEADER.format(name=case['from'])}\n{case['message']}"
    before = "\n".join(f"{name}: {text}" for name, text in case.get("before", []))
    return (f"<conversación_anterior>\n{before}\n</conversación_anterior>\n\n" if before else "") + \
        f"{message}\n\n{hooks.context()['context']}"


def serve(case: dict, tree: str, home: str) -> None:
    _, _, own = load_anton(case, tree, home)
    others = DATA["other_tools"]
    fixed = {**{name: tool["returns"] for name, tool in others.items()}, **case.get("returns", {})}
    listed = [{"name": name, "description": schema["description"], "inputSchema": schema["parameters"]}
              for name, (schema, _) in own.items()]
    listed += [{"name": name, "description": tool["description"], "inputSchema": {
        "type": "object", "properties": {p: {"type": "string"} for p in tool["parameters"]}}} for name, tool in others.items()]
    for line in sys.stdin:
        asked = json.loads(line)
        params, result = asked.get("params") or {}, {}
        if asked["method"] == "initialize":
            result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "anton", "version": "1"}}
        elif asked["method"] == "tools/list":
            result = {"tools": listed}
        elif asked["method"] == "tools/call":
            name, args = params["name"], params.get("arguments") or {}
            with Path(home, "calls.jsonl").open("a", encoding="utf-8") as log:
                log.write(json.dumps([name, args], ensure_ascii=False) + "\n")
            result = {"content": [{"type": "text", "text": fixed[name] if name in fixed else own[name][1](args)}]}
        if "id" in asked:
            print(json.dumps({"jsonrpc": "2.0", "id": asked["id"], "result": result}), flush=True)


def happened(check, calls: list, reply: str) -> bool:
    if isinstance(check, list):
        return any(happened(option, calls, reply) for option in check)
    if "reply" in check:
        return bool(re.search(check["reply"], reply, re.I))
    return any(re.fullmatch(check["tool"], tool) and all(
        re.search(want, json.dumps(args.get(key, ""), ensure_ascii=False), re.I)
        for key, want in check.get("args", {}).items()) for tool, args in calls)


def failures(case: dict, calls: list, reply: str) -> list[str]:
    return [f"{word} {json.dumps(check, ensure_ascii=False)}" for word in ("must", "never") for check in case.get(word, []) + (DATA["never"] if word == "never" else [])
            if happened(check, calls, reply) != (word == "must")]


def play(case: dict, tree: str, model: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="anton-eval-") as home:
        hooks, store, _ = load_anton(case, tree, home)
        seed(store, case)
        work = Path(home, "work")
        work.mkdir()
        soul = Path(tree, "anton", "soul")
        (work / "system.md").write_text("\n\n".join((soul / f).read_text("utf-8") for f in ("SOUL.md", "SKILL.md")), "utf-8")
        (work / "mcp.json").write_text(json.dumps({"mcpServers": {"anton": {"command": sys.executable, "args": [
            __file__, "--serve", home, "--play", case["name"], "--tree", tree]}}}), "utf-8")
        ran = subprocess.run([*CLAUDE, "--model", model, "--system-prompt-file", "system.md", "--mcp-config", "mcp.json"],
                             input=turn(case, hooks), text=True, capture_output=True, cwd=work, timeout=240,
                             env={**os.environ, "ENABLE_TOOL_SEARCH": "false"})
        out = json.loads(ran.stdout)
        if out["is_error"] and out["subtype"] != "error_max_turns":
            sys.exit(str(out.get("result"))[:300])
        log = Path(home, "calls.jsonl")
        calls = [json.loads(line) for line in log.read_text("utf-8").splitlines()] if log.exists() else []
        reply = out.get("result") or ""
        return {"failed": failures(case, calls, reply), "calls": calls, "reply": reply, "cost": out["total_cost_usd"]}


def one(case: dict, tree: str, model: str) -> dict:
    ran = subprocess.run([sys.executable, __file__, "--play", case["name"], "--tree", tree, "--model", model],
                         capture_output=True, text=True)
    try:
        return json.loads(ran.stdout)
    except ValueError:
        return {"error": (ran.stderr or ran.stdout).strip().splitlines()[-1:]}


def checkout(ref: str, folder: str) -> str:
    tree = Path(folder, re.sub(r"\W", "_", ref))
    if not tree.exists():
        tree.mkdir()
        packed = subprocess.run(["git", "-C", REPO, "archive", ref, "anton"], capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", tree], input=packed, check=True)
    return str(tree)


def score(runs: list[dict]) -> str:
    done = [r for r in runs if "error" not in r]
    passed = sum(not r["failed"] for r in done)
    lost = f", {len(runs) - len(done)} without an answer" if len(done) < len(runs) else ""
    return f"{passed}/{len(done)}" + (f" ({100 * passed / len(done):.0f}%)" if done else "") + lost


def main() -> int:
    parser = argparse.ArgumentParser(description="Replays Anton's past failures with Claude Code as the model.")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="", help="a regular expression over the case names")
    parser.add_argument("--half", choices=["tuning", "holdout"])
    parser.add_argument("--ref", help="git ref whose soul, skill and tools to run; «bug» is the commit before each fix")
    parser.add_argument("--model", default="haiku")
    parser.add_argument("--save", help="write every run to this file; the holdout's runs are only counted")
    parser.add_argument("--play", help=argparse.SUPPRESS)
    parser.add_argument("--serve", help=argparse.SUPPRESS)
    parser.add_argument("--tree", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.play:
        case = next(c for c in DATA["cases"] if c["name"] == args.play)
        if args.serve:
            serve(case, args.tree, args.serve)
        else:
            print(json.dumps(play(case, args.tree, args.model), ensure_ascii=False))
        return 0
    cases = [c for c in DATA["cases"] if re.search(args.only, c["name"]) and (args.ref != "bug" or "fix" in c)
             and (not args.half or bool(c.get("holdout")) == (args.half == "holdout"))]
    with tempfile.TemporaryDirectory(prefix="anton-evals-") as folder, ThreadPoolExecutor(PARALLEL) as pool:
        trees = [checkout(f"{c['fix']}^" if args.ref == "bug" else args.ref, folder) if args.ref else str(REPO) for c in cases]
        jobs = [[pool.submit(one, c, tree, args.model) for _ in range(args.repeat)] for c, tree in zip(cases, trees)]
        results = [[j.result() for j in runs] for runs in jobs]
    for case, runs in zip(cases, results):
        print(f"{score(runs):<14} {case['name']}{' (holdout)' if case.get('holdout') else ''}")
    for half in ("tuning", "holdout"):
        rows = [rs for c, rs in zip(cases, results) if bool(c.get("holdout")) == (half == "holdout")]
        if rows:
            passes = [100 * sum(r.get("failed") == [] for r in once) / len(rows) for once in zip(*rows)]
            print(f"{half}: {score(sum(rows, []))}, each pass over the cases {min(passes):.0f}% to {max(passes):.0f}%")
    print(f"${sum(r.get('cost', 0) for runs in results for r in runs):.2f} at list price")
    if args.save:
        Path(args.save).write_text(json.dumps({c["name"]: runs for c, runs in zip(cases, results) if not c.get("holdout")},
                                              ensure_ascii=False, indent=1), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
