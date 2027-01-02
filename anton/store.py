"""Anton's one SQLite file (anton/anton.db): every group it is in, everything said there, its polls, the turns it owes
a conversation, its reminders, the mailboxes of its pages, and each person's linked T3 Code with the threads Anton
launched there. A tool only ever reads the chat its call comes from."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import unicodedata
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import bridge, secrecy, settings

log = logging.getLogger("anton")

DEFAULT_COLOR = "#346BF1"
ADMINS_FRESH = timedelta(minutes=10)
WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre")

VERSION = 6
TWIN_SECONDS = 5
MINUTE = 60
LONG_ENOUGH = 20
GAP = "[mensaje que no pude leer: WhatsApp no lo descifró]"
JOURNAL_TRIGGERS = (
    """CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
  INSERT INTO messages_fts(rowid, text, name) VALUES (new.id, new.text, new.name); END""",
    """CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE OF text, name ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, text, name) VALUES ('delete', old.id, old.text, old.name);
  INSERT INTO messages_fts(rowid, text, name) VALUES (new.id, new.text, new.name); END""",
    """CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, text, name) VALUES ('delete', old.id, old.text, old.name); END""",
)
GAME_TABLES = (
    """CREATE TABLE IF NOT EXISTS game_boards (chat TEXT NOT NULL, game TEXT NOT NULL, id TEXT NOT NULL UNIQUE,
  PRIMARY KEY(chat, game))""",
    """CREATE TABLE IF NOT EXISTS game_scores (chat TEXT NOT NULL, game TEXT NOT NULL, player TEXT NOT NULL,
  name TEXT NOT NULL, score INTEGER NOT NULL, at TEXT NOT NULL, PRIMARY KEY(chat, game, player))""",
    """CREATE TABLE IF NOT EXISTS game_picks (chat TEXT NOT NULL, game TEXT NOT NULL, question TEXT NOT NULL,
  player TEXT NOT NULL, name TEXT NOT NULL, pick INTEGER NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY(chat, game, question, player))""",
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (chat TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY, chat TEXT NOT NULL, at TEXT NOT NULL, sender TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'text', key TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'live', UNIQUE(chat, key));
CREATE INDEX IF NOT EXISTS messages_chat_at ON messages(chat, at);
CREATE INDEX IF NOT EXISTS messages_chat ON messages(chat);
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(text, name, content='messages', content_rowid='id',
  tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS people (chat TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
  last_at TEXT NOT NULL, PRIMARY KEY(chat, id));
CREATE TABLE IF NOT EXISTS decisions (poll TEXT PRIMARY KEY, chat TEXT NOT NULL, data TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (chat TEXT PRIMARY KEY, key TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY, chat TEXT NOT NULL, text TEXT NOT NULL, expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY, chat TEXT NOT NULL, text TEXT NOT NULL, at TEXT NOT NULL,
  by TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS boxes (id TEXT PRIMARY KEY, chat TEXT NOT NULL, person TEXT NOT NULL, name TEXT NOT NULL,
  expires TEXT NOT NULL, used TEXT);
CREATE TABLE IF NOT EXISTS agents (person TEXT NOT NULL, base TEXT NOT NULL, rank INTEGER NOT NULL,
  label TEXT NOT NULL DEFAULT '', client TEXT NOT NULL DEFAULT '', token TEXT NOT NULL DEFAULT '',
  revoke TEXT NOT NULL DEFAULT '', token_url TEXT NOT NULL DEFAULT '', state TEXT, verifier TEXT, chat TEXT NOT NULL,
  at TEXT NOT NULL, PRIMARY KEY(person, base));
CREATE TABLE IF NOT EXISTS agent_guests (person TEXT PRIMARY KEY, name TEXT NOT NULL, org TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS agent_threads (id TEXT PRIMARY KEY, person TEXT NOT NULL, base TEXT NOT NULL,
  asker TEXT NOT NULL, chat TEXT NOT NULL, name TEXT NOT NULL DEFAULT '', title TEXT NOT NULL, done TEXT NOT NULL DEFAULT '', asked TEXT NOT NULL DEFAULT '',
  open INTEGER NOT NULL DEFAULT 1, down INTEGER NOT NULL DEFAULT 0, at TEXT NOT NULL, said TEXT NOT NULL DEFAULT '',
  next TEXT NOT NULL DEFAULT '', repo TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS agent_notices (chat TEXT NOT NULL, key TEXT NOT NULL, thread TEXT NOT NULL,
  PRIMARY KEY(chat, key));
CREATE TABLE IF NOT EXISTS agent_asks (person TEXT PRIMARY KEY, chat TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
  request TEXT NOT NULL, project TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',
  thread TEXT NOT NULL DEFAULT '', repo TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS watches (id INTEGER PRIMARY KEY, chat TEXT NOT NULL, handle TEXT NOT NULL,
  about TEXT NOT NULL, by TEXT NOT NULL DEFAULT '', seen TEXT NOT NULL, down INTEGER NOT NULL DEFAULT 0,
  at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS github_repos (repo INTEGER NOT NULL, chat TEXT NOT NULL, name TEXT NOT NULL,
  PRIMARY KEY(repo, chat));
CREATE TABLE IF NOT EXISTS github_orgs (org TEXT NOT NULL, chat TEXT NOT NULL, name TEXT NOT NULL,
  PRIMARY KEY(org, chat));
CREATE TABLE IF NOT EXISTS github_asks (name TEXT NOT NULL, chat TEXT NOT NULL, link TEXT NOT NULL,
  by TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, PRIMARY KEY(name, chat));
CREATE TABLE IF NOT EXISTS quotas (agent TEXT NOT NULL, name TEXT NOT NULL, used REAL NOT NULL, resets TEXT NOT NULL,
  read_at TEXT NOT NULL, warned INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(agent, name));
CREATE TABLE IF NOT EXISTS finance (chat TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS projects (chat TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS finance_keys (hash TEXT PRIMARY KEY, chat TEXT NOT NULL, kind TEXT NOT NULL,
  tab TEXT NOT NULL DEFAULT '', expires TEXT NOT NULL, used TEXT);
CREATE TABLE IF NOT EXISTS finance_mails (chat TEXT NOT NULL, id TEXT NOT NULL, at TEXT NOT NULL, result TEXT NOT NULL,
  shape TEXT NOT NULL DEFAULT '', reader INTEGER NOT NULL DEFAULT 0, asked INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(chat, id));
CREATE TABLE IF NOT EXISTS finance_moves (chat TEXT NOT NULL, id TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL,
  amount REAL NOT NULL, label TEXT NOT NULL, category TEXT NOT NULL, person INTEGER NOT NULL, salary INTEGER NOT NULL,
  via TEXT NOT NULL, balance REAL, ref TEXT NOT NULL, exact INTEGER NOT NULL, PRIMARY KEY(chat, id));
CREATE TABLE IF NOT EXISTS finance_notes (id INTEGER PRIMARY KEY, chat TEXT NOT NULL, text TEXT NOT NULL,
  button TEXT NOT NULL DEFAULT '', tab TEXT NOT NULL DEFAULT '', at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS funds (chat TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fund_entries (id INTEGER PRIMARY KEY, chat TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('charge', 'payment', 'expense', 'adjustment')), person TEXT NOT NULL DEFAULT '',
  month TEXT NOT NULL CHECK (month GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'), amount_cents INTEGER NOT NULL,
  author TEXT NOT NULL, source_message TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK (status IN ('pending', 'confirmed', 'void')), opening INTEGER NOT NULL DEFAULT 0,
  at TEXT NOT NULL, decided_by TEXT, decided_at TEXT);
CREATE INDEX IF NOT EXISTS fund_entries_chat ON fund_entries(chat, status);
CREATE UNIQUE INDEX IF NOT EXISTS fund_one_charge ON fund_entries(chat, person, month) WHERE kind = 'charge';
CREATE TABLE IF NOT EXISTS fund_keys (hash TEXT PRIMARY KEY, chat TEXT NOT NULL, person TEXT NOT NULL,
  device TEXT NOT NULL DEFAULT '', expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS replies (chat TEXT NOT NULL, key TEXT NOT NULL, quoted TEXT NOT NULL,
  mine INTEGER NOT NULL, text TEXT NOT NULL DEFAULT '', PRIMARY KEY(chat, key));
CREATE TABLE IF NOT EXISTS admin_actions (id INTEGER PRIMARY KEY, chat TEXT NOT NULL, poll TEXT NOT NULL UNIQUE,
  what TEXT NOT NULL, done TEXT NOT NULL, command TEXT NOT NULL, asker TEXT NOT NULL, asker_name TEXT NOT NULL,
  asker_admin INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending', at TEXT NOT NULL, expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS admin_log (id INTEGER PRIMARY KEY, action INTEGER NOT NULL, at TEXT NOT NULL,
  event TEXT NOT NULL, person TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '');
""" + "".join(f"{made};\n" for made in (*JOURNAL_TRIGGERS, *GAME_TABLES))


def _upgrade(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] >= VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        conn.execute("DROP TABLE IF EXISTS agents")
        conn.execute("DROP TABLE IF EXISTS agent_threads")
    if version < 2 and conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'dino_boards'").fetchone():
        for table in GAME_TABLES:
            conn.execute(table)
        conn.execute("INSERT INTO game_boards(chat, game, id) SELECT chat, 'dino', id FROM dino_boards")
        conn.execute("INSERT INTO game_scores(chat, game, player, name, score, at) "
                     "SELECT chat, 'dino', player, name, score, at FROM dino_scores")
        conn.execute("DROP TABLE dino_boards")
        conn.execute("DROP TABLE dino_scores")
    if version < 3 and conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'finance_mails'").fetchone():
        for column in ("reader", "asked"):
            conn.execute(f"ALTER TABLE finance_mails ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
    if version < 4:
        threads = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'agent_threads'").fetchone()
        if threads:
            for column in ("said", "next"):
                conn.execute(f"ALTER TABLE agent_threads ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'agent_asks'").fetchone():
            for column in ("title", "thread"):
                conn.execute(f"ALTER TABLE agent_asks ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            if threads:
                conn.execute("UPDATE agent_asks SET thread = COALESCE((SELECT t.id FROM agent_threads t WHERE t.asker = "
                             "agent_asks.person ORDER BY t.chat = agent_asks.chat DESC, t.at DESC LIMIT 1), '') "
                             "WHERE follow_up = 1")
            conn.execute("ALTER TABLE agent_asks DROP COLUMN follow_up")
    if version < 5:
        for table, column in (("agent_guests", "org"), ("agent_threads", "repo"), ("agent_asks", "repo")):
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone():
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    if version < 6:
        _merge_twins(conn)
        secrecy.clean_actions(conn)
    conn.execute(f"PRAGMA user_version = {VERSION}")
    conn.commit()


@contextmanager
def connect():
    conn = sqlite3.connect(settings.data() / "anton.db", timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        _upgrade(conn)
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def iso(at: datetime) -> str:
    return at.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse(value) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def human(at: datetime, tz: ZoneInfo) -> str:
    local = at.astimezone(tz)
    return f"{WEEKDAYS[local.weekday()]} {local.day} de {MONTHS[local.month - 1]}, {local:%H:%M}"


def bare(user_id) -> str:
    """«593…@s.whatsapp.net», «593…:12@…» or «1234…@lid» → its digits."""
    return re.sub(r"[:@].*$", "", str(user_id or "").strip()).lstrip("+")


def own_ids() -> set[str]:
    try:
        creds = json.loads((settings.whatsapp_session() / "creds.json").read_text("utf-8"))
        return {bare((creds.get("me") or {}).get(k)) for k in ("id", "lid")} - {""}
    except (OSError, ValueError):
        return set()


def jid(person: str) -> str:
    # A LID is 15 digits or more; a phone number with its country code is shorter.
    return f"{person}@lid" if len(person) >= 15 else f"{person}@s.whatsapp.net"


def plain(text) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def aliases(ids) -> list[str]:
    """Each id with its other form (phone number ↔ LID), from the lid-mapping files Baileys keeps in the session."""
    folder = settings.whatsapp_session()
    found, queue = set(), [bare(i) for i in ids if i]
    while queue:
        current = queue.pop()
        if not current.isdigit() or current in found:
            continue
        found.add(current)
        for suffix in ("", "_reverse"):
            try:
                queue.append(bare(json.loads((folder / f"lid-mapping-{current}{suffix}.json").read_text("utf-8-sig"))))
            except (OSError, ValueError):
                pass
    return sorted(found)


def load(conn: sqlite3.Connection, chat: str) -> dict:
    row = conn.execute("SELECT data FROM groups WHERE chat = ?", (chat,)).fetchone()
    data = json.loads(row["data"]) if row else {}
    for key, default in (("mode", "normal"), ("roles", []), ("goals", []), ("corrections", []), ("brain", ""),
                         ("color", DEFAULT_COLOR)):
        data.setdefault(key, default)
    return data


def save(conn: sqlite3.Connection, chat: str, data: dict) -> None:
    conn.execute("INSERT INTO groups(chat, data) VALUES (?, ?) ON CONFLICT(chat) DO UPDATE SET data = excluded.data",
                 (chat, json.dumps(data, ensure_ascii=False)))


def known(conn: sqlite3.Connection, chat: str) -> bool:
    return conn.execute("SELECT 1 FROM groups WHERE chat = ?", (chat,)).fetchone() is not None


MEDIA_MARK = re.compile(
    r"^(?:\[(?:archivo|foto|imagen|video|audio|sticker|image|ptt|gif|document|media)\b[^\]]*\]|"
    r"<?(?:multimedia omitido|media omitted|(?:imagen|image|video|audio|sticker|gif|documento|document) "
    r"(?:omitid[oa]|omitted)|(?:adjunto|attached):[^\n]*|[^\n]+\((?:archivo adjunto|file attached)\))>?)", re.I)
MEDIA = "[media]"
MEDIA_KINDS = ("media", "image", "video", "gif", "document", "ptt", "audio", "sticker")
EDITED_MARK = re.compile(r"<(?:se editó este mensaje|this message was edited)\.?>\s*$", re.I)


def _same_words(text: str) -> str:
    text = unicodedata.normalize("NFKC", "".join(c for c in str(text) if unicodedata.category(c) != "Cf"))
    text = EDITED_MARK.sub("", text).strip()
    if text.casefold().startswith("[audio"):
        return MEDIA
    caption = MEDIA_MARK.sub("", text, count=1).strip()
    text = caption or MEDIA if MEDIA_MARK.match(text) else text
    return " ".join(re.sub(r"[*_~\ufe0f]", "", text).casefold().split())


def _same_message(row, other) -> bool:
    words, others = _same_words(row["text"]), _same_words(other["text"])
    return words == others or MEDIA in (words, others) and all(
        said == MEDIA or r["kind"] in MEDIA_KINDS for said, r in ((words, row), (others, other)))


class _Twins:
    def __init__(self, conn: sqlite3.Connection, chat: str):
        self.conn, self.chat, self.taken = conn, chat, set()
        self.ids: dict[str, str] = {}
        self.people: dict[str, set[str]] = {"anton": {"anton"}}
        for row in conn.execute("SELECT DISTINCT sender, name FROM messages WHERE chat = ? AND sender <> '' AND "
                                "name <> ''", (chat,)):
            self.people.setdefault(plain(row["name"]) or row["name"], set()).add(self._id(row["sender"]))

    def _id(self, sender: str) -> str:
        if sender not in self.ids:
            self.ids[sender] = min(aliases([sender]) or [sender], key=len)
        return self.ids[sender]

    def _person(self, row) -> str:
        if row["sender"]:
            return self._id(row["sender"])
        known = self.people.get(plain(row["name"]) or row["name"], set())
        return next(iter(known)) if len(known) == 1 else ""

    def renamed(self, row, first) -> bool:
        person, found = self._person(row), self._person(first)
        told_apart = parse(row["at"]).second or len(_same_words(row["text"])) >= LONG_ENOUGH
        return not (person and found and person != found) and bool(told_apart)

    def _distance(self, row, other) -> float | None:
        if row["source"] == other["source"] == "live" or "gap" in (row["source"], other["source"]):
            return None
        if not _same_message(row, other):
            return None
        person, found = self._person(row), self._person(other)
        if person and found and person != found:
            return None
        at, was = parse(row["at"]), parse(other["at"])
        by_minute = any(r["source"] == "export" and not when.second for r, when in ((row, at), (other, was)))
        apart = abs((at - was).total_seconds())
        if apart >= MINUTE if by_minute else apart > TWIN_SECONDS:
            return None
        same = person and person == found or plain(row["name"]) == plain(other["name"])
        return apart if same else apart + MINUTE

    def find(self, row, other_sources: bool = False) -> sqlite3.Row | None:
        at = parse(row["at"])
        near = self.conn.execute("SELECT * FROM messages WHERE chat = ? AND at BETWEEN ? AND ?", (
            self.chat, iso(at - timedelta(seconds=MINUTE)), iso(at + timedelta(seconds=MINUTE)))).fetchall()
        close = [(distance, other["id"], other) for other in near if other["id"] not in self.taken
                 and other["id"] != row["id"] and not (other_sources and other["source"] == row["source"]) and (distance := self._distance(row, other)) is not None]
        return min(close, key=lambda c: c[:2])[2] if close else None


def _merge_twins(conn: sqlite3.Connection) -> None:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'messages'").fetchone():
        return
    for trigger in ("messages_ai", "messages_au", "messages_ad"):
        conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
    for (chat,) in conn.execute("SELECT DISTINCT chat FROM messages WHERE source IN ('export', 'shared')").fetchall():
        twins = _Twins(conn, chat)
        for source in ("export", "shared"):
            twins.taken = set()
            kept: dict[tuple, sqlite3.Row] = {}
            for row in conn.execute("SELECT * FROM messages WHERE chat = ? AND source = ? ORDER BY at, id",
                                    (chat, source)).fetchall():
                first = kept.setdefault((row["at"], _same_words(row["text"])), row)
                twin = None if first is not row and twins.renamed(row, first) else twins.find(row, other_sources=True)
                if twin:
                    twins.taken.add(twin["id"])
                if twin or first is not row and twins.renamed(row, first):
                    conn.execute("DELETE FROM messages WHERE id = ?", (row["id"],))
        data = load(conn, chat)
        if data.get("history"):
            data["history"].update(_history(conn, chat))
            save(conn, chat, data)
    conn.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
    for trigger in JOURNAL_TRIGGERS:
        conn.execute(trigger)


def add_message(conn: sqlite3.Connection, chat: str, at: datetime, text: str, *, sender: str = "", name: str = "",
                kind: str = "text", key: str | None = None, source: str = "live", twins: _Twins | None = None) -> bool:
    text = str(text or "").strip()
    if not text:
        return False
    key = key or hashlib.sha1("\x1f".join((iso(at), sender or name, text)).encode()).hexdigest()[:20]
    row = {"id": None, "at": iso(at), "sender": sender, "name": name, "text": text, "kind": kind, "source": source}
    if twins and (twin := twins.find(row)):
        twins.taken.add(twin["id"])
        return False
    if source == "live":
        conn.execute("DELETE FROM messages WHERE chat = ? AND key = ? AND source = 'gap'", (chat, key))
    cur = conn.execute("INSERT OR IGNORE INTO messages(chat, at, sender, name, text, kind, key, source) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (chat, iso(at), sender, name, text, kind, key, source))
    if cur.rowcount and twins:
        twins.taken.add(cur.lastrowid)
    elif cur.rowcount and source == "live":
        _replace_imported(conn, chat, {**row, "id": cur.lastrowid})
    if cur.rowcount and sender and source != "anton":
        conn.execute("INSERT INTO people(chat, id, name, last_at) VALUES (?, ?, ?, ?) ON CONFLICT(chat, id) DO UPDATE "
                     "SET name = CASE WHEN excluded.name <> '' AND excluded.last_at >= people.last_at "
                     "THEN excluded.name ELSE people.name END, last_at = MAX(people.last_at, excluded.last_at)",
                     (chat, sender, name, iso(at)))
    return bool(cur.rowcount)


def _replace_imported(conn: sqlite3.Connection, chat: str, row: dict) -> None:
    at = parse(row["at"])
    if not conn.execute("SELECT 1 FROM messages WHERE chat = ? AND at BETWEEN ? AND ? AND source IN ('export', 'shared')",
                        (chat, iso(at - timedelta(seconds=MINUTE)), iso(at + timedelta(seconds=MINUTE)))).fetchone():
        return
    twin = _Twins(conn, chat).find(row)
    if twin and twin["source"] in ("export", "shared"):
        conn.execute("DELETE FROM messages WHERE id = ?", (twin["id"],))


def write_heard(conn: sqlite3.Connection, chat: str, key: str, text: str) -> None:
    conn.execute("UPDATE messages SET text = ?, kind = 'audio' WHERE chat = ? AND key = ?", (text, chat, key))


def note_reply(conn: sqlite3.Connection, chat: str, data: dict) -> None:
    key, quoted = str(data.get("messageId") or ""), str(data.get("quotedMessageId") or "")
    if key and quoted and str(data.get("quotedRemoteJid") or chat) == chat:
        conn.execute("INSERT OR IGNORE INTO replies(chat, key, quoted, mine, text) VALUES (?, ?, ?, ?, ?)",
                     (chat, key, quoted, bare(data.get("quotedParticipant")) in own_ids(),
                      str(data.get("quotedText") or "")[:500]))


def heard_before(chat: str, key: str) -> str:
    with connect() as conn:
        row = conn.execute("SELECT text FROM messages WHERE chat = ? AND key = ? AND kind = 'audio' "
                           "AND text LIKE '[audio transcrito%'", (chat, key)).fetchone()
    return row["text"] if row else ""


def note_sent(chat: str, text: str, at: datetime | None = None) -> None:
    """What Anton says in a chat goes in that chat's journal too."""
    with connect() as conn:
        add_message(conn, chat, at or settings.now(), text, sender="anton", name="Anton", source="anton")


def remember_session(chat: str, key: str) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO sessions(chat, key) VALUES (?, ?) ON CONFLICT(chat) DO UPDATE SET key = excluded.key",
                     (chat, key))


# -- the history: exported chats and what WhatsApp shares ------------------------------------------------------

# iPhone: «[9/12/26, 18:05:11] Mateo: …»; Android: «9/12/26 18:05 - Mateo: …» (with «, » or «a. m.» in some
# locales). Lines without «Name:» are WhatsApp's own notices.
_TIME = r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([ap])?\.?\s*(?:m\.?)?"
IOS_LINE = re.compile(rf"^\[(\d{{1,2}})[/.-](\d{{1,2}})[/.-](\d{{2,4}}),?\s+{_TIME}\]\s+([^:]{{1,80}}?):\s(.*)$", re.I)
ANDROID_LINE = re.compile(rf"^(\d{{1,2}})[/.-](\d{{1,2}})[/.-](\d{{2,4}}),?\s+{_TIME}\s+[-–]\s+([^:]{{1,80}}?):\s(.*)$",
                          re.I)
ANY_START = re.compile(r"^\[?\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4},?\s+\d{1,2}:\d{2}")
MEDIA_OMITTED = re.compile(r"^<?(?:multimedia omitido|media omitted|imagen omitida|image omitted|video omitido|"
                           r"video omitted|audio omitido|audio omitted|sticker omitido|sticker omitted|"
                           r"documento omitido|document omitted|gif omitido|gif omitted|adjunto:.*|attached:.*)>?$", re.I)
EXPORT_NAME = re.compile(r"(?i)(whatsapp|chat).*\.(zip|txt)$")


class HistoryError(Exception):
    pass


def export_text(path: Path) -> str:
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".txt")]
            if not names:
                raise HistoryError("ese .zip no trae el chat (.txt) adentro.")
            raw = zf.read(next((n for n in names if "chat" in n.lower()), names[0]))
    else:
        raw = path.read_bytes()
    return raw.decode("utf-8-sig", errors="replace")


def parse_export(text: str, tz: ZoneInfo) -> list[dict]:
    lines = [unicodedata.normalize("NFC", ln.replace(" ", " ").replace(" ", " ").lstrip("‎﻿"))
             for ln in text.splitlines()]
    raw: list[list] = []
    for ln in lines:
        m = IOS_LINE.match(ln) or ANDROID_LINE.match(ln)
        if m:
            raw.append([*m.groups()[:7], m[8].strip(), m[9]])
        elif raw and ln.strip() and not ANY_START.match(ln):
            raw[-1][8] += "\n" + ln
    day_first = not any(int(r[1]) > 12 for r in raw) or any(int(r[0]) > 12 for r in raw)
    out = []
    for d1, d2, y, hh, mm, ss, ampm, name, body in raw:
        day, month = (int(d1), int(d2)) if day_first else (int(d2), int(d1))
        year = int(y) + (2000 if len(y) == 2 else 0)
        hour = int(hh) % 12 + (12 if (ampm or "").lower() == "p" else 0) if ampm else int(hh)
        try:
            at = datetime(year, month, day, hour, int(mm), int(ss or 0), tzinfo=tz)
        except ValueError:
            continue
        body = body.strip().lstrip("‎")
        kind = "text"
        if MEDIA_OMITTED.match(body):
            body, kind = "[archivo]", "media"
        out.append({"at": at, "name": name.lstrip("~ ").strip(), "text": body, "kind": kind})
    return out


def _history(conn: sqlite3.Connection, chat: str) -> dict:
    stats = conn.execute("SELECT COUNT(*) n, MIN(at) a, MAX(at) b, COUNT(DISTINCT name) p FROM messages "
                         "WHERE chat = ? AND source <> 'anton'", (chat,)).fetchone()
    return {"messages": stats["n"], "from": stats["a"], "to": stats["b"], "people": stats["p"]}


def import_rows(chat: str, rows: list[dict], source: str) -> dict:
    with connect() as conn:
        twins = _Twins(conn, chat)
        added = sum(add_message(conn, chat, r["at"], r["text"], sender=r.get("sender", ""), name=r.get("name", ""),
                                kind=r.get("kind", "text"), source=source, twins=twins) for r in rows)
        data = load(conn, chat)
        data["history"] = {**_history(conn, chat), "imported_at": iso(settings.now())}
        save(conn, chat, data)
    return {"added": added, **data["history"]}


def import_export(chat: str, path: Path) -> dict:
    rows = parse_export(export_text(path), settings.tz())
    if not rows:
        raise HistoryError("no encontré mensajes en ese archivo: ¿es el chat exportado desde WhatsApp?")
    return import_rows(chat, rows, "export")


def import_bundle(chat: str, path: Path) -> dict:
    """The recent messages WhatsApp shares with a new member, as the bridge decoded them: [{ts, sender, name, text}]."""
    items = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for item in items if isinstance(items, list) else []:
        at = datetime.fromtimestamp(int(item["ts"]), timezone.utc) if item.get("ts") else parse(item.get("at"))
        if at and str(item.get("text") or "").strip():
            rows.append({"at": at, "sender": bare(item.get("sender")), "name": str(item.get("name") or ""),
                         "text": str(item["text"])})
    if not rows:
        raise HistoryError("el historial compartido llegó vacío.")
    return import_rows(chat, rows, "shared")


# -- who is who ------------------------------------------------------------------------------------------------


def admins(conn: sqlite3.Connection, chat: str, now: datetime) -> set[str]:
    """Every id (number and LID) of the group's WhatsApp admins and of whoever added Anton; cached a few minutes."""
    data = load(conn, chat)
    cached = data.get("admins") or {}
    if "anton" not in cached or parse(cached["at"]) < now - ADMINS_FRESH:
        meta = bridge.group(chat)
        if meta:
            if meta.get("subject"):
                data["name"] = meta["subject"]
            if "description" in meta:
                data["description"] = str(meta.get("description") or "").strip()[:2000]
            for key, field in (("isCommunity", "is_community"), ("isCommunityAnnounce", "is_community_announce"),
                               ("announce", "announce")):
                if key in meta:
                    data[field] = bool(meta[key])
            if meta.get("participants"):
                people, me, anton = meta["participants"], set(aliases(own_ids())), {}
                for p in people:
                    if me & {bare(i) for i in (p.get("id"), p.get("phone"), p.get("lid"))}:
                        anton, p["admin"] = {"anton": bool(p.get("admin"))}, False
                data["admins"] = {"ids": sorted({bare(i) for p in people if p.get("admin")
                                                 for i in (p.get("id"), p.get("phone"), p.get("lid")) if i}), "at": iso(now),
                                  **anton}
                data["participants"] = [{"ids": sorted({bare(i) for i in (p.get("id"), p.get("phone"), p.get("lid")) if i}),
                                         "admin": bool(p.get("admin"))} for p in people]
                cached = data["admins"]
            save(conn, chat, data)
    return set(cached.get("ids") or []) | set(data.get("added_by") or [])


def expire_admins(conn: sqlite3.Connection, chat: str) -> None:
    data = load(conn, chat)
    if data.get("admins"):
        data["admins"]["at"] = iso(datetime.fromtimestamp(0, timezone.utc))
        save(conn, chat, data)


def is_admin(conn: sqlite3.Connection, chat: str, ids, now: datetime) -> bool:
    found = admins(conn, chat, now)
    return not found or bool(found & set(aliases(ids)))  # nobody known to ask: nobody is locked out


def name_of(conn: sqlite3.Connection, chat: str, ids) -> str:
    for i in aliases(ids):
        row = conn.execute("SELECT name FROM people WHERE id = ? AND name <> '' ORDER BY chat = ? DESC, last_at DESC",
                           (i, chat)).fetchone()
        if row:
            return row["name"]
    return ""


MENTION = re.compile(r"@(\d{6,})\b")


def named(conn: sqlite3.Connection, chat: str, text: str, own: set[str]) -> str:
    def name(m):
        if m[1] in own:
            return "@Anton"
        who = name_of(conn, chat, [m[1]])
        return f"@{who}" if who else m[0]
    return MENTION.sub(name, text)


def groups_of(conn: sqlite3.Connection, ids) -> list[str]:
    """Every group Anton is in with this person: they wrote there, they are a participant, or they added it."""
    ids = aliases(ids)
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    chats = {r["chat"] for r in conn.execute(f"SELECT DISTINCT chat FROM people WHERE id IN ({marks})", ids)}
    for row in conn.execute("SELECT chat, data FROM groups"):
        data = json.loads(row["data"])
        inside = {i for p in data.get("participants") or [] for i in p.get("ids", [])} | set(data.get("added_by") or [])
        if set(ids) & inside:
            chats.add(row["chat"])
    private = {r["chat"] for r in conn.execute("SELECT chat FROM finance")}
    return sorted(c for c in chats - private if c.endswith("@g.us") and not load(conn, c).get("left_at"))
