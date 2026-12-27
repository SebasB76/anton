from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import quote

from . import bridge, group, settings
from .store import connect, human, iso

log = logging.getLogger("anton")

POLL = 60
DOWN_NOTICE = 10800
WATCH_TURN = ("[Sistema: @{handle} publicó en X (ahora es {now}, hora de aquí):\n{posts}\n\nEn este chat {by} te pidió "
              "avisar de esto: «{about}». Si ninguno de esos posts trata de eso, responde exactamente [SILENT] y nada "
              "más. Si alguno sí, no reenvíes el post ni lo cites: escribe el aviso con tus palabras, en español, para "
              "que se entienda de un vistazo:\n"
              "1. Un titular con un emoji y en negrita que diga qué pasa y cuándo en hora de aquí, p. ej. «🔄 **Reset "
              "de Codex hoy a las 23:00**».\n"
              "2. Una o dos líneas de qué significa para quien lo pidió: cuánto falta desde ahora y qué conviene hacer "
              "(p. ej., si se reinician los límites, que gaste sin miedo lo que le queda antes de esa hora; si ya cayó, que "
              "ya tiene todo de nuevo).\n"
              "3. Si el post agrega algo útil (el motivo, a quién aplica), una línea con eso.\n"
              "4. Al final, solo el enlace del post.\n"
              "Nada más: sin saludos ni preguntas.]")


class Unreadable(group.GroupError):
    pass


def handle_of(value: str) -> str:
    value = str(value or "").strip()
    found = re.search(r"(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})", value) or re.fullmatch(r"@?([A-Za-z0-9_]{1,15})", value)
    if not found:
        raise group.GroupError(f"«{value}» no es una cuenta de X: pásame su @ o su enlace.")
    return found[1].lower()


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "anton/1.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise Unreadable(f"X no respondió ({exc.code})") from None
    except (OSError, ValueError) as exc:
        raise Unreadable(f"X no respondió ({exc.__class__.__name__})") from None


def posts(handle: str) -> list[dict]:
    failed = []
    for source in (_fxtwitter, _vxtwitter):
        try:
            found = source(handle)
        except Unreadable as exc:
            failed.append(str(exc))
            continue
        own = [p for p in found if p["id"].isdigit() and p["reply_to"] in ("", handle)]
        return sorted(own, key=lambda p: int(p["id"]))
    raise Unreadable(" / ".join(failed))


def _fxtwitter(handle: str) -> list[dict]:
    data = _get(f"{settings.x_api('https://api.fxtwitter.com')}/2/profile/{quote(handle)}/statuses?count=20")
    return [{"id": str(r.get("id") or ""), "text": r.get("text"), "url": r.get("url"), "at": r.get("created_timestamp"),
             "author": (r.get("author") or {}).get("screen_name") or handle,
             "reply_to": ((r.get("replying_to") or {}).get("screen_name") or "").lower(),
             "quote": (r.get("quote") or {}).get("text") or ""} for r in data.get("results") or []]


def _vxtwitter(handle: str) -> list[dict]:
    minute = int(time.time()) // 60
    uncached = "".join(c.upper() if minute >> i & 1 else c for i, c in enumerate(handle))
    data = _get(f"{settings.x_api('https://api.vxtwitter.com')}/{quote(uncached)}?with_tweets=true")
    return [{"id": str(t.get("tweetID") or ""), "text": t.get("text"),
             "url": str(t.get("tweetURL") or "").replace("https://twitter.com/", "https://x.com/"),
             "at": t.get("date_epoch"), "author": "" if t.get("retweetURL") else handle,
             "reply_to": str(t.get("replyingTo") or "").lower(), "quote": ""} for t in data.get("latest_tweets") or []]


def _line(post: dict, handle: str, tz) -> str:
    at = datetime.fromtimestamp(int(post.get("at") or 0), timezone.utc)
    text = str(post.get("text") or "").strip() or "(sin texto)"
    author = post["author"].lower()
    shared = "" if author == handle else f", compartió de @{post['author']}" if author else ", compartido"
    line = f"• {human(at, tz)}{shared}: «{text}»" + (f" (citando: «{post['quote']}»)" if post["quote"] else "")
    return f"{line} {post.get('url') or ''}".strip()


def add(chat: str, by: str, account: str, about: str, now: datetime) -> dict:
    handle, about = handle_of(account), str(about or "").strip()
    if not about:
        raise group.GroupError("falta «about»: de qué quieres que te avise.")
    try:
        latest = posts(handle)
        seen = latest[-1]["id"] if latest else "0"
    except Unreadable:
        seen = ""
    with connect() as conn:
        conn.execute("INSERT INTO watches(chat, handle, about, by, seen, at) VALUES (?, ?, ?, ?, ?, ?)",
                     (chat, handle, about[:500], by, seen, iso(now)))
    return {**listed(chat), "x_responde": bool(seen)}


def remove(chat: str, watch_id: int) -> dict:
    with connect() as conn:
        if not conn.execute("DELETE FROM watches WHERE id = ? AND chat = ?", (watch_id, chat)).rowcount:
            raise group.GroupError("no hay una vigilancia con ese id en este chat.")
    return listed(chat)


def listed(chat: str) -> dict:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM watches WHERE chat = ? ORDER BY id", (chat,)).fetchall()
    return {"vigilando": [{"id": r["id"], "cuenta": f"@{r['handle']}", "avisar_de": r["about"], "pidio": r["by"]}
                          for r in rows]}


def start(unloaded: threading.Event) -> None:
    threading.Thread(target=_run, args=(unloaded,), name="anton-x", daemon=True).start()


def _run(unloaded: threading.Event) -> None:
    failing: dict[str, float] = {}
    while not unloaded.wait(settings.seconds("ANTON_X_POLL", POLL).total_seconds()):
        try:
            check(failing)
        except Exception:
            log.exception("anton-x")


def check(failing: dict[str, float]) -> None:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM watches ORDER BY id").fetchall()
    tz = settings.tz()
    for handle in sorted({r["handle"] for r in rows}):
        mine = [r for r in rows if r["handle"] == handle]
        try:
            latest = posts(handle)
        except Unreadable as exc:
            log.warning("no pude leer a @%s: %s", handle, exc)
            since = failing.setdefault(handle, time.monotonic())
            if time.monotonic() - since >= settings.seconds("ANTON_X_DOWN", DOWN_NOTICE).total_seconds():
                for row in mine:
                    if not row["down"]:
                        _say(row["chat"], f"No puedo leer a @{handle} en X desde hace un rato. Sigo intentando "
                                          "y aviso cuando vuelva.")
                        _set(row["id"], down=1)
            continue
        failing.pop(handle, None)
        for row in mine:
            if row["down"]:
                _say(row["chat"], f"Volví a leer a @{handle} en X.")
                _set(row["id"], down=0)
            if not row["seen"]:
                _set(row["id"], seen=latest[-1]["id"] if latest else "0")
                continue
            fresh = [p for p in latest if int(p["id"]) > int(row["seen"])]
            if not fresh:
                continue
            group.queue_turn(row["chat"], WATCH_TURN.format(
                handle=handle, now=human(settings.now(), tz), posts="\n".join(_line(p, handle, tz) for p in fresh),
                by=row["by"] or "alguien", about=row["about"]))
            _set(row["id"], seen=fresh[-1]["id"])


def _set(watch_id: int, **values) -> None:
    with connect() as conn:
        conn.execute(f"UPDATE watches SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                     (*values.values(), watch_id))


def _say(chat: str, text: str) -> None:
    try:
        group.notify(chat, text)
    except bridge.BridgeError as exc:
        log.warning("aviso de X sin enviar: %s", exc)
