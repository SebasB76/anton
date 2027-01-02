from __future__ import annotations

import base64
import json
import logging
import re
import threading
import urllib.error
import urllib.request
from urllib.parse import quote, unquote

from . import group, settings
from .store import aliases, connect, groups_of, iso, jid

log = logging.getLogger("anton")

POLL = 60
PAGE_CHARS = 40_000
PER_PAGE = 100
MERGED_SHOWN = 10
LINK = re.compile(r"(?i)(?:https?://)?(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)([^\s?#]*)")
NAME = re.compile(r"([\w.-]+)/([\w.-]+)")
OPENED_TURN = ("[Sistema: ya puedes leer el repo {repo} de GitHub. {by} te había pedido algo de {link} y no pudiste entrar. "
               "Hazlo ahora con `github` y responde aquí con el resultado, nombrando a {by}.]")
_account: dict[str, str] = {}


class GitHubError(group.GroupError):
    pass


class Missing(GitHubError):
    pass


def _call(path: str, method: str = "GET", accept: str = "application/vnd.github+json"):
    headers = {"Accept": accept, "User-Agent": "anton/1.0", "X-GitHub-Api-Version": "2022-11-28"}
    if token := settings.github_token():
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(settings.github_api("https://api.github.com") + path, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 409):
            raise Missing("eso no existe en GitHub.") from None
        if exc.code == 401:
            raise GitHubError("GitHub ya no acepta mi cuenta: el capitán tiene que renovar el token.") from None
        if exc.code == 429 or exc.headers.get("X-RateLimit-Remaining") == "0":
            raise GitHubError("GitHub me pidió esperar: hice demasiadas consultas. Inténtalo en un rato.") from None
        raise GitHubError(f"GitHub no respondió ({exc.code}).") from None
    except (OSError, ValueError) as exc:
        raise GitHubError(f"GitHub no respondió ({exc.__class__.__name__}).") from None


def _all(path: str) -> list[dict]:
    found, page = [], 1
    while True:
        batch = _call(f"{path}{'&' if '?' in path else '?'}per_page={PER_PAGE}&page={page}")
        found += batch
        if len(batch) < PER_PAGE:
            return found
        page += 1


def account() -> str:
    token = settings.github_token()
    if token and token not in _account:
        _account[token] = _call("/user")["login"]
    return _account.get(token, "")


def parse(link: str) -> tuple[str, list[str]]:
    link = str(link or "").strip()
    found = LINK.search(link) or NAME.fullmatch(link)
    if not found:
        raise GitHubError(f"«{link}» no es un enlace de GitHub: pásame el del repo, un archivo, un PR, un issue o un commit.")
    owner, repo = found[1], found[2].removesuffix(".git")
    rest = _segments(unquote(found[3])) if found.re is LINK else []
    if {owner, repo} & {"", ".", ".."}:
        raise GitHubError(f"«{link}» no es un repo de GitHub.")
    return f"{owner}/{repo}".lower(), rest


def _segments(path: str) -> list[str]:
    parts = [p for p in path.split("/") if p]
    if {".", ".."} & set(parts):
        raise GitHubError("esa ruta no es de un archivo del repo.")
    return parts


def _find(name: str) -> dict | None:
    try:
        return _call(f"/repos/{name}")
    except Missing:
        return None


def _accept(name: str) -> dict | None:
    for invitation in _all("/user/repository_invitations"):
        if invitation["repository"]["full_name"].lower() == name and not invitation.get("expired"):
            _call(f"/user/repository_invitations/{invitation['id']}", "PATCH")
            return _call(f"/repos/{name}")
    return None


def _open(conn, chat: str, repo: dict) -> None:
    conn.execute("INSERT INTO github_repos(repo, chat, name) VALUES (?, ?, ?) ON CONFLICT(repo, chat) DO UPDATE "
                 "SET name = excluded.name", (repo["id"], chat, repo["full_name"]))


def grant_chat(chat: str, name: str) -> bool:
    if not chat.endswith("@g.us") or not settings.github_token():
        return False
    try:
        repo = _find(name)
    except GitHubError:
        return False
    if not repo or not repo.get("private"):
        return False
    with connect() as conn:
        _open(conn, chat, repo)
    return True


def _org(name: str) -> str:
    return name.split("/")[0].lower()


def _may_open(conn, repo: dict, chat: str, ids: list[str]) -> bool:
    holders = {r["chat"] for r in conn.execute("SELECT chat FROM github_repos WHERE repo = ? UNION SELECT chat FROM "
                                               "github_orgs WHERE org = ?", (repo["id"], _org(repo["full_name"])))}
    own = aliases(ids)
    if chat in holders:
        return True
    if set(own) & set(aliases([settings.captain()])) or holders & {*groups_of(conn, ids), *map(jid, own)}:
        if chat.endswith("@g.us"):
            _open(conn, chat, repo)
        return True
    return False


def _opened(conn, chat: str, ids: list[str]) -> tuple[list[str], list[str]]:
    chats = [chat] if chat.endswith("@g.us") else [chat, *map(jid, aliases(ids)), *groups_of(conn, ids)]
    marks = ",".join("?" * len(chats))
    return tuple([r["name"] for r in conn.execute(f"SELECT DISTINCT name FROM {table} WHERE chat IN ({marks}) ORDER BY "
                                                  "name", chats)] for table in ("github_orgs", "github_repos"))


def _repos_of(org: str) -> list[str]:
    return [r["full_name"] for r in _all(f"/orgs/{quote(org, safe='')}/repos?sort=pushed")]


def _reach(name: str, link: str, chat: str, ids: list[str], by: str) -> dict:
    repo = _find(name)
    if repo and not repo["private"]:
        return repo
    login = account()
    if not login:
        raise GitHubError(f"{name} no existe o es privado, y todavía no tengo cuenta de GitHub: solo leo repos "
                          "públicos hasta que el capitán me conecte una.")
    with connect() as conn:
        if repo and _may_open(conn, repo, chat, ids):
            conn.execute("DELETE FROM github_asks WHERE name = ? AND chat = ?", (name, chat))
            return repo
        orgs, _ = _opened(conn, chat, ids)
    if not repo and _org(name) in map(str.lower, orgs):
        raise Missing(f"no hay un repo {name}. Los que hay: {', '.join(_repos_of(_org(name)))}. Si está claro cuál es, "
                      "llama otra vez con ese.")
    if invited := _accept(name):
        with connect() as conn:
            _open(conn, chat, invited)
            conn.execute("DELETE FROM github_asks WHERE name = ?", (name,))
        return invited
    with connect() as conn:
        conn.execute("INSERT INTO github_asks(name, chat, link, by, at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(name, chat) DO "
                     "UPDATE SET link = excluded.link, by = excluded.by, at = excluded.at",
                     (name, chat, link, by, iso(settings.now())))
    raise GitHubError(
        f"no puedo entrar a {name} desde este chat: no existe o es privado. Guardé el pedido. Si ya lo leo en otro "
        "grupo, basta con que el capitán o alguien de ese grupo me lo pida aquí una vez. Si no, quien administra el "
        f"repo invita a la cuenta @{login} en https://github.com/{name}/settings/access; yo acepto la invitación y sigo aquí "
        "sin que nadie repita nada. Di las dos opciones.")


def about(chat: str, ids: list[str]) -> dict:
    login = account()
    if not login:
        raise GitHubError("todavía no tengo cuenta de GitHub: solo leo repos públicos hasta que el capitán me conecte una.")
    with connect() as conn:
        orgs, repos = _opened(conn, chat, ids)
    return {"account": f"@{login}", "private_repos_in_this_chat": repos,
            "organizations_in_this_chat": {org: _repos_of(org) for org in orgs}}


def context(chat: str, ids: list[str]) -> str:
    if not settings.github_token():
        return ""
    with connect() as conn:
        orgs, repos = _opened(conn, chat, ids)
    reach = [f"todos los repos de {org}, también los privados" for org in orgs] + repos
    return (f"GitHub: aquí ya lees {'; '.join(reach)}. No hace falta permiso ni invitación, aunque antes hayas dicho que no "
            "podías: si algo depende del código, míralo con `github` antes de contestar.") if reach else ""


def open_org(org: str, chats: list[str]) -> dict:
    try:
        name = _call(f"/orgs/{quote(org, safe='')}")["login"]
    except Missing:
        raise GitHubError(f"no hay una organización «{org}» en GitHub.") from None
    repos = _repos_of(name)
    with connect() as conn:
        conn.execute("DELETE FROM github_orgs WHERE org = ?", (name.lower(),))
        conn.executemany("INSERT INTO github_orgs(org, chat, name) VALUES (?, ?, ?)",
                         [(name.lower(), chat, name) for chat in dict.fromkeys(chats)])
        asks = [dict(r) for r in conn.execute("SELECT * FROM github_asks ORDER BY at")
                if _org(r["name"]) == name.lower() and r["chat"] in chats]
    for ask in asks:
        if repo := _find(ask["name"]):
            with connect() as conn:
                conn.execute("DELETE FROM github_asks WHERE name = ? AND chat = ?", (ask["name"], ask["chat"]))
            _retake(ask, repo)
    return {"organization": name, "repos": repos}


def _retake(ask: dict, repo: dict) -> None:
    group.queue_turn(ask["chat"], OPENED_TURN.format(repo=repo["full_name"], by=ask["by"] or "alguien", link=ask["link"]))


def read(link: str, path: str, page: int, chat: str, ids: list[str], by: str) -> dict:
    if not chat:
        raise GitHubError("no sé en qué chat estoy.")
    name, rest = parse(link)
    inside = _segments(path)
    repo = _reach(name, link, chat, ids, by)
    base = f"/repos/{repo['full_name']}"
    kind, target = (rest[0] if rest else ""), (rest[1] if len(rest) > 1 else "")
    numbered = kind in ("pull", "issues") and target.isdigit()
    splits = range(2, len(rest) + 1) if kind in ("blob", "tree", "raw", "blame") else ()
    if inside:
        ref = f"refs/pull/{target}/head" if kind == "pull" and numbered else target if kind == "commit" else ""
        text = _content(base, [("/".join(rest[1:i]), inside) for i in splits] or [(ref, inside)])
    elif kind == "pull" and numbered:
        text = _pull(base, target)
    elif kind == "issues" and numbered:
        text = _issue(base, target)
    elif kind == "commit" and target:
        text = _commit(base, target)
    elif splits:
        text = _content(base, [("/".join(rest[1:i]), rest[i:]) for i in splits])
    elif kind in ("", "pulls", "issues"):
        text = _overview(base, repo)
    else:
        raise GitHubError("ese enlace de GitHub no lo sé leer: pásame el del repo, un archivo, un PR, un issue o un commit.")
    pages = max(1, -(-len(text) // PAGE_CHARS))
    page = max(1, min(page, pages))
    return {"repo": repo["full_name"], "page": page, "pages": pages,
            "text": text[(page - 1) * PAGE_CHARS:page * PAGE_CHARS],
            **({"message": f"Falta: pide page {page + 1}, con el mismo link y path, antes de opinar del resto."} if page < pages else {})}


def _overview(base: str, repo: dict) -> str:
    try:
        tree = _call(f"{base}/git/trees/{quote(repo['default_branch'], safe='')}?recursive=1")
    except Missing:
        tree = {"tree": []}
    files = [t["path"] for t in tree["tree"] if t["type"] == "blob"]
    open_items = [f"- {'PR' if i.get('pull_request') else 'Issue'} #{i['number']} «{i['title']}», de {i['user']['login']}"
                  for i in _call(f"{base}/issues?state=open&per_page={PER_PAGE}")]
    closed = _call(f"{base}/pulls?state=closed&sort=updated&direction=desc&per_page={PER_PAGE}")
    merged = sorted((p for p in closed if p.get("merged_at")), key=lambda p: p["merged_at"], reverse=True)[:MERGED_SHOWN]
    return "\n\n".join([
        f"{repo['full_name']}: {repo.get('description') or 'sin descripción'}. Rama principal: {repo['default_branch']}. "
        f"Último push: {repo.get('pushed_at')}.",
        f"PRs e issues abiertos{f' (los {PER_PAGE} más nuevos)' if len(open_items) == PER_PAGE else ''}:\n"
        + ("\n".join(open_items) or "(ninguno)"),
        "Últimos PRs fusionados:\n" + ("\n".join(
            f"- PR #{p['number']} «{p['title']}», de {p['user']['login']}, {p['merged_at']}" for p in merged) or "(ninguno)"),
        f"Archivos{' (la lista viene cortada: abre las carpetas con «path»)' if tree.get('truncated') else ''}:\n"
        + ("\n".join(files) or "(vacío)")])


def _content(base: str, places: list[tuple[str, list[str]]]) -> str:
    for ref, parts in places:
        try:
            found = _call(f"{base}/contents/{quote('/'.join(parts))}" + (f"?ref={quote(ref, safe='')}" if ref else ""),
                          accept="application/vnd.github.object+json")
            break
        except Missing:
            continue
    else:
        raise Missing(f"no encuentro «{'/'.join(places[0][1])}» en esa rama del repo.")
    if found["type"] == "dir":
        return f"Carpeta {found['path'] or '/'}:\n" + "\n".join(
            e["path"] + ("/" if e["type"] == "dir" else "") for e in found["entries"])
    if found["type"] != "file":
        raise GitHubError(f"«{found['path']}» es un {found['type']}, no un archivo que pueda leer.")
    if found["encoding"] != "base64":
        raise GitHubError(f"«{found['path']}» pesa {found['size'] / 1e6:.1f} MB: es muy grande para leerlo.")
    try:
        return base64.b64decode(found["content"]).decode("utf-8")
    except UnicodeDecodeError:
        raise GitHubError(f"«{found['path']}» no es un archivo de texto.") from None


def _diff(files: list[dict]) -> str:
    return "\n\n".join(f"=== {f['filename']} ({f['status']}, +{f['additions']} −{f['deletions']})\n"
                       + (f.get("patch") or "(sin diff: es binario o muy grande)") for f in files)


def _said(comment: dict) -> str:
    where = f" en {comment['path']}:{comment.get('line') or '?'}" if comment.get("path") else ""
    state = f" [{comment['state']}]" if comment.get("state") else ""
    return f"- {(comment.get('user') or {}).get('login', '?')}{state}{where}: {comment.get('body') or '(sin texto)'}"


def _talk(comments: list[dict]) -> str:
    return "Comentarios:\n" + ("\n".join(map(_said, comments)) or "(ninguno)")


def _pull(base: str, number: str) -> str:
    pr = _call(f"{base}/pulls/{number}")
    state = "fusionado" if pr.get("merged") else "borrador" if pr.get("draft") else pr["state"]
    return "\n\n".join([
        f"PR #{number} «{pr['title']}», de {pr['user']['login']}: {pr['head']['ref']} → {pr['base']['ref']}, {state}, "
        f"{pr['changed_files']} archivos, +{pr['additions']} −{pr['deletions']}.",
        pr.get("body") or "(sin descripción)",
        _talk(_all(f"{base}/issues/{number}/comments") + _all(f"{base}/pulls/{number}/reviews")
              + _all(f"{base}/pulls/{number}/comments")),
        _diff(_all(f"{base}/pulls/{number}/files"))])


def _issue(base: str, number: str) -> str:
    issue = _call(f"{base}/issues/{number}")
    return "\n\n".join([f"Issue #{number} «{issue['title']}», de {issue['user']['login']}, {issue['state']}.",
                        issue.get("body") or "(sin descripción)", _talk(_all(f"{base}/issues/{number}/comments"))])


def _commit(base: str, sha: str) -> str:
    commit = _call(f"{base}/commits/{quote(sha, safe='')}")
    about = commit["commit"]
    return "\n\n".join([f"Commit {commit['sha'][:10]}, de {about['author']['name']}, {about['author']['date']}.",
                        about["message"], _diff(commit.get("files") or [])])


def status(conn) -> dict:
    try:
        login = account()
    except GitHubError as exc:
        login = f"error: {exc}"
    orgs: dict[str, list[str]] = {}
    for r in conn.execute("SELECT o.name org, g.data FROM github_orgs o LEFT JOIN groups g ON g.chat = o.chat ORDER BY o.org"):
        orgs.setdefault(r["org"], []).append(json.loads(r["data"] or "{}").get("name") or "?")
    return {"account": login or None, "organizations": orgs,
            "repos": [r["name"] for r in conn.execute("SELECT name FROM github_repos ORDER BY name")],
            "waiting": [r["name"] for r in conn.execute("SELECT name FROM github_asks ORDER BY name")]}


def start(unloaded: threading.Event) -> None:
    threading.Thread(target=_run, args=(unloaded,), name="anton-github", daemon=True).start()


def _run(unloaded: threading.Event) -> None:
    while not unloaded.wait(settings.seconds("ANTON_GITHUB_POLL", POLL).total_seconds()):
        try:
            _resume()
        except GitHubError as exc:
            log.warning("no pude revisar las invitaciones de GitHub: %s", exc)
        except Exception:
            log.exception("anton-github")


def _resume() -> None:
    if not settings.github_token():
        return
    with connect() as conn:
        asks = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM github_asks ORDER BY at")}
    if not asks:
        return
    for invited in {i["repository"]["full_name"].lower() for i in _all("/user/repository_invitations")} & set(asks):
        repo, ask = _accept(invited), asks[invited]
        if not repo:
            continue
        with connect() as conn:
            _open(conn, ask["chat"], repo)
            conn.execute("DELETE FROM github_asks WHERE name = ?", (invited,))
        _retake(ask, repo)
