from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta

HIDDEN = "[oculto]"
UNREPEATED = "(parece tener una clave, así que no lo repito)"
ASKED_BEFORE = timedelta(minutes=10)
NAMES = re.compile(r"\b(?:contrase[ñn]as?|claves?|passwords?|passwd|pwd|passcodes?|credencial(?:es)?|credentials?|secrets?|"
                   r"secretos?|tokens?|api[ _-]?keys?|private[ _-]?keys?|access codes?|"
                   r"c[oó]digos? de (?:acceso|seguridad|verificaci[oó]n)|otp)\b|(?<!\w)\.env\b", re.I)
VALUES = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)|"
                    r"\b(?:sk|pk|rk|ghp|gho|ghu|ghs|github_pat|glpat|xox[abeprs]|hf|npm|pypi)[-_][\w-]{6,}|"
                    r"\bAKIA[0-9A-Z]{8,}|\bAIza[\w-]{10,}|\beyJ[\w.-]{8,}|"
                    r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\s*[=:]\s*\S+|\b\w+://[^\s/:@]+:[^\s/@]+@\S+|"
                    r"\b(?=[\w+/=-]*[a-z])(?=[\w+/=-]*[A-Z])(?=[\w+/=-]*\d)[\w+/=-]{20,}|\b[0-9a-f]{32,}\b", re.S)
QUOTED_MESSAGE = re.compile(r"(el mensaje de .*?): «.*» en «", re.S)
QUOTED_NAME = re.compile(r"(nombre del grupo a|ahora se llama) «.*?»", re.S)


def sensitive(*texts) -> bool:
    return any(NAMES.search(str(text or "")) or VALUES.search(str(text or "")) for text in texts)


def cover(text: str, hide: bool = False) -> str:
    if hide or sensitive(text):
        text = QUOTED_MESSAGE.sub(rf"\1 {UNREPEATED} en «", text)
        text = QUOTED_NAME.sub(rf"\1 {HIDDEN}", text)
    return VALUES.sub(HIDDEN, text)


def spent_command(command: str) -> str:
    order = json.loads(command)
    if sensitive(order.get("text")):
        order["text"] = HIDDEN
    return json.dumps(order, ensure_ascii=False)


def clean_actions(conn: sqlite3.Connection) -> None:
    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"admin_actions", "admin_log", "messages"} <= tables:
        return
    for action in conn.execute("SELECT * FROM admin_actions").fetchall():
        people = action["asker"].split()
        since = (datetime.fromisoformat(action["at"]) - ASKED_BEFORE).isoformat(timespec="seconds")
        asked = conn.execute(f"SELECT text FROM messages WHERE chat = ? AND sender IN ({','.join('?' * len(people))}) AND "
                             "at BETWEEN ? AND ? ORDER BY id DESC LIMIT 1",
                             (action["chat"], *people, since, action["at"])).fetchone()
        entries = conn.execute("SELECT id, detail FROM admin_log WHERE action = ?", (action["id"],)).fetchall()
        hide = sensitive(action["what"], action["command"], asked and asked["text"], *(e["detail"] for e in entries))
        command = action["command"] if action["state"] in ("pending", "running") else spent_command(action["command"])
        conn.execute("UPDATE admin_actions SET what = ?, done = ?, command = ? WHERE id = ?",
                     (cover(action["what"], hide), cover(action["done"], hide), command, action["id"]))
        for entry in entries:
            conn.execute("UPDATE admin_log SET detail = ? WHERE id = ?", (cover(entry["detail"], hide), entry["id"]))
        poll = conn.execute("SELECT id, text FROM messages WHERE chat = ? AND key = ?",
                            (action["chat"], action["poll"])).fetchone()
        if poll:
            conn.execute("UPDATE messages SET text = ? WHERE id = ?", (cover(poll["text"], hide), poll["id"]))
        if action["state"] == "done" and json.loads(action["command"]).get("action") == "delete" and "replies" in tables:
            conn.execute("UPDATE replies SET text = '' WHERE chat = ? AND quoted = ?",
                         (action["chat"], json.loads(action["command"])["target"]))
