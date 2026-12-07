"""«Agreguemos esta funcionalidad»: the captain asks Anton for a change to Anton itself, and Anton programs it.

Only the captain, in a private chat, has the tool (`program_feature`). The work runs in a thread of the gateway so
the chat goes on: a fresh clone of the repo, a branch, and a coding agent (Hermes on its own home, anton/builder-home: terminal and
files, no WhatsApp, the repo's AGENTS.md as its rules) that writes the change and its tests. Then this module commits,
pushes, opens the PR, waits for its checks and sends the captain the PR with a poll: «🚀 Mergear» merges it into
main, «🗑️ Descartar» closes it. Deploying stays the captain's Redeploy click in Coolify.

The GitHub token never reaches the agent: the clone's remote has no token and the agent's env does not carry it.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

from . import bridge, group, settings, store

log = logging.getLogger("anton")

AGENT_TIMEOUT = 50 * 60
CHECKS_WAIT = 12 * 60
PR_FILE = ".anton-pr.json"
PROMPT = """Eres el programador de Anton y estás en una copia recién clonada de su repositorio, en una rama nueva.

El capitán (el dueño de Anton) pidió esto por WhatsApp:

«{request}»

1. Lee AGENTS.md entero y sigue sus reglas.
2. Busca en el código dónde vive lo que hay que cambiar y haz el cambio completo, sin versiones de juguete, con su
   prueba E2E en tests/e2e/ y los docs que el cambio deja mal.
3. Corre `python3 -m ruff check .` si está, y arregla lo que marque.
4. Escribe {pr_file} con {{"title": "<conventional commit en inglés>", "body": "## What\\n<qué cambia, en inglés>"}}.
5. No hagas commit, push ni PR: eso lo hago yo con tu {pr_file}. No toques nada fuera de esta carpeta.

Al final, en dos líneas: qué cambiaste y qué no pudiste probar."""


class BuilderError(group.GroupError):
    pass


def _token() -> str:
    token = settings.github_token()
    if not token:
        raise BuilderError("no tengo GITHUB_TOKEN: sin él no puedo abrir el PR.")
    return token


def _gh(method: str, path: str, payload: dict | None = None) -> dict:
    req = urllib.request.Request(f"https://api.github.com/repos/{settings.repo()}{path}", method=method,
                                 data=json.dumps(payload).encode() if payload is not None else None, headers={
                                     "Authorization": f"Bearer {_token()}", "Accept": "application/vnd.github+json",
                                     "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        raise BuilderError(f"GitHub respondió {exc.code}: {exc.read()[:200].decode(errors='replace')}") from None
    return json.loads(raw) if raw else {}


def start(request: str, now: datetime) -> dict:
    request = " ".join(str(request or "").split())
    if len(request) < 8:
        raise BuilderError("dime qué funcionalidad quieres, en una o dos frases.")
    _token()
    threading.Thread(target=run, args=(request, now), name="anton-builder", daemon=True).start()
    return {"message": "Empecé a programarlo en segundo plano. Dile en una línea que lo programas tú y que le avisas "
                       "cuando el PR esté listo (suele tomar de 15 a 40 minutos)."}


def _git(work, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=work, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise BuilderError(f"git {args[0]} falló: {proc.stderr.strip()[-300:]}")
    return proc.stdout


def run(request: str, now: datetime) -> None:
    captain = store.jid(settings.captain())
    stamp = now.astimezone(settings.tz()).strftime("%Y%m%d-%H%M%S")
    work = settings.data() / "builder" / stamp
    try:
        token, repo = _token(), settings.repo()
        branch = f"anton/{stamp}-{re.sub(r'[^a-z0-9]+', '-', request.lower())[:40].strip('-') or 'change'}"
        work.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth", "30", f"https://x-access-token:{token}@github.com/{repo}.git",
                        str(work)], check=True, capture_output=True, timeout=600)
        _git(work, "remote", "set-url", "origin", f"https://github.com/{repo}.git")  # the agent never sees the token
        _git(work, "checkout", "-b", branch)
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}
        agent = subprocess.run([shutil.which("hermes") or "hermes", "chat", "-q",
                                PROMPT.format(request=request, pr_file=PR_FILE), "--oneshot", "-Q", "--yolo",
                                "--max-turns", "200"], cwd=work, env={**env, "TERMINAL_CWD": str(work),
                                                                        "HERMES_HOME": str(settings.builder_home())},
                               capture_output=True, text=True, timeout=AGENT_TIMEOUT)
        said = (agent.stdout or "").strip()[-500:]
        meta = {}
        try:
            meta = json.loads((work / PR_FILE).read_text(encoding="utf-8"))
            (work / PR_FILE).unlink()
        except (OSError, ValueError):
            pass
        if not _git(work, "status", "--porcelain").strip():
            group.notify(captain, f"No logré programar «{request}»: el agente no dejó cambios.\n\n{said}")
            return
        title = str(meta.get("title") or f"feat: {request[:60]}")[:120]
        body = str(meta.get("body") or f"## What\n{request}") + "\n\nProgrammed by Anton's builder; not run end to end."
        _git(work, "add", "-A")
        _git(work, "-c", "user.name=Anton", "-c", "user.email=anton@users.noreply.github.com", "commit", "-m", title)
        _git(work, "push", f"https://x-access-token:{token}@github.com/{repo}.git", f"HEAD:{branch}")
        pr = _gh("POST", "/pulls", {"title": title, "head": branch, "base": "main", "body": body})
        verdict = {"success": "✅ pasaron", "failure": "❌ fallaron", "pending": "⏳ siguen corriendo"}[
            wait_checks(pr["head"]["sha"])]
        text = f"PR #{pr['number']} listo: «{title}». Sus pruebas {verdict}.\n\n{said}"
        bridge.page(captain, text, "🔎 Ver el PR", pr["html_url"])
        store.note_sent(captain, text)
        group.send_poll(captain, "¿Lo subo a main?", ["🚀 Mergear", "🗑️ Descartar"],
                        {"kind": "builder", "pr": pr["number"]}, settings.now())
    except Exception as exc:
        log.exception("builder: %s", request)
        try:
            group.notify(captain, f"⚠️ No pude terminar «{request}»: {exc}")
        except bridge.BridgeError:
            pass
    finally:
        shutil.rmtree(work, ignore_errors=True)


def wait_checks(sha: str) -> str:
    deadline = time.monotonic() + CHECKS_WAIT
    time.sleep(20)
    while True:
        runs = _gh("GET", f"/commits/{sha}/check-runs").get("check_runs") or []
        if runs and all(r.get("status") == "completed" for r in runs):
            return "success" if all(r.get("conclusion") in ("success", "neutral", "skipped") for r in runs) else "failure"
        if time.monotonic() > deadline:
            return "pending"
        time.sleep(20)


def decide(number: int, merge: bool) -> str:
    """The captain's vote on the PR's poll: what to tell him."""
    try:
        pr = _gh("GET", f"/pulls/{number}")
        if pr.get("state") != "open":
            return f"El PR #{number} ya no está abierto."
        if not merge:
            _gh("PATCH", f"/pulls/{number}", {"state": "closed"})
            return f"Descartado: cerré el PR #{number}."
        _gh("PUT", f"/pulls/{number}/merge", {"merge_method": "merge"})
        try:
            _gh("DELETE", f"/git/refs/heads/{pr['head']['ref']}")
        except BuilderError:
            pass
    except BuilderError as exc:
        return f"⚠️ {exc}"
    return (f"Mergeado a main ✅ (PR #{number}). Para que esté en vivo falta tu clic en Redeploy de la app de Anton en "
            "Coolify: ese paso no lo hago yo.")
