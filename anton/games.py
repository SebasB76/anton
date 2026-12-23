from __future__ import annotations

import json
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache

from . import settings
from .store import connect, iso, plain

MAX_NAME = 24
ANONYMOUS_FROM = 3


class GameError(Exception):
    pass


@dataclass(frozen=True)
class Game:
    title: str
    text: str
    button: str
    asked: str
    max_score: int = 0
    deck: str = ""
    page: dict = field(default_factory=dict)


RATHER = r"(?:el )?(?:juego )?(?:de )?que (?:prefieres|prefieren)"
GAMES = {
    "dino": Game("Dino", "🦖 A ver quién llega más lejos. El ranking es solo de este grupo.", "🦖 Jugar",
                 r"(?:el )?(?:juego del )?dino", max_score=99999, page={"k": "dino"}),
    "older": Game("¿Qué fue primero?", "⏳ Dos cosas y una salió antes. Toca la más antigua: un error y se acaba. El "
                  "ranking es solo de este grupo.", "⏳ Jugar",
                  r"(?:el )?(?:juego )?(?:de )?(?:el )?que (?:fue|salio) primero", max_score=999, page={"k": "older"}),
    "rather": Game("¿Qué prefieres?", "🤔 Dos opciones y tienes que elegir una. Al votar ves qué eligió cada quien del "
                   "grupo.", "🤔 Elegir", RATHER, deck="normal", page={"k": "rather", "deck": "normal"}),
    "rather_spicy": Game("¿Qué prefieres? Lámpara", "🌶️ Dos opciones lámparas y tienes que elegir una. Nadie ve qué "
                         "elegiste: solo salen porcentajes.", "🌶️ Elegir",
                         RATHER + r" (?:en )?(?:modo |version )?(?:lamparas?|picante)", deck="spicy",
                         page={"k": "rather", "deck": "spicy"}),
    "games": Game("Minijuegos", "🎮 Los minijuegos del grupo. Elige uno.", "🎮 Ver los juegos",
                  r"(?:los |el menu de )?(?:mini ?)?juegos", page={"k": "games"}),
}
MENU = ("dino", "older", "rather")
ASKS = {kind: re.compile(rf"(?:anton )?(?:pon|manda|pasa|abre)(?:me|nos)? {game.asked}(?: porfa| por favor)?")
        for kind, game in GAMES.items()}


def asked(text) -> str:
    said = plain(text)
    return next((kind for kind, asks in ASKS.items() if asks.fullmatch(said)), "")


def _board(conn: sqlite3.Connection, chat: str, kind: str) -> dict:
    conn.execute("INSERT OR IGNORE INTO game_boards(chat, game, id) VALUES (?, ?, ?)",
                 (chat, kind, secrets.token_urlsafe(18)))
    row = conn.execute("SELECT id FROM game_boards WHERE chat = ? AND game = ?", (chat, kind)).fetchone()
    return {**GAMES[kind].page, "t": GAMES[kind].title, "board": row["id"]}


def page(conn: sqlite3.Connection, chat: str, kind: str, data: dict) -> dict:
    look = {"g": data.get("name") or "", "c": data.get("color")}
    if kind == "games":
        return {**look, "k": "games", "t": GAMES[kind].title, "games": [_board(conn, chat, k) for k in MENU]}
    return {**look, **_board(conn, chat, kind)}


def ranking(conn: sqlite3.Connection, chat: str, kind: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT name, score FROM game_scores WHERE chat = ? AND game = ? "
                                          "ORDER BY score DESC, at LIMIT 10", (chat, kind))]


def rankings(conn: sqlite3.Connection, chat: str) -> list[str]:
    out = []
    for kind, game in GAMES.items():
        if game.max_score and (rows := ranking(conn, chat, kind)):
            out.append(f"Ranking de «{game.title}» en este grupo:\n" + "\n".join(
                f"{i}. {r['name']}: {r['score']}" for i, r in enumerate(rows, 1)))
    return out


def _owner(conn: sqlite3.Connection, board: str) -> tuple[str, str, Game]:
    row = conn.execute("SELECT chat, game FROM game_boards WHERE id = ?", (board,)).fetchone()
    if row is None:
        raise GameError("este juego no es de ningún grupo.")
    return row["chat"], row["game"], GAMES[row["game"]]


def _name(value) -> str:
    printable = "".join(c for c in str(value or "") if c.isprintable())
    return " ".join(printable.split())[:MAX_NAME]


def scores(board: str, now: datetime, played: dict | None = None) -> list[dict]:
    with connect() as conn:
        chat, kind, game = _owner(conn, board)
        if not game.max_score:
            raise GameError("este juego no tiene ranking.")
        if played is not None:
            name, score = _name(played.get("name")), played.get("score")
            if not name or type(score) is not int or not 0 < score <= game.max_score:
                raise GameError("faltan «name» y «score».")
            conn.execute("INSERT INTO game_scores(chat, game, player, name, score, at) VALUES (?, ?, ?, ?, ?, ?) "
                         "ON CONFLICT(chat, game, player) DO UPDATE SET name = excluded.name, score = excluded.score, "
                         "at = excluded.at WHERE excluded.score > game_scores.score",
                         (chat, kind, plain(name) or name, name, score, iso(now)))
        return ranking(conn, chat, kind)


@cache
def _questions(deck: str) -> frozenset[str]:
    return frozenset(json.loads((settings.PACKAGE / "web" / "rather.json").read_text(encoding="utf-8"))[deck])


def picks(board: str, now: datetime, picked: dict | None = None) -> dict[str, dict]:
    with connect() as conn:
        chat, kind, game = _owner(conn, board)
        if not game.deck:
            raise GameError("este juego no lleva votos.")
        secret = game.deck == "spicy"
        if picked is not None:
            name = _name(picked.get("name"))
            player = re.sub(r"[^\w-]", "", str(picked.get("device") or ""))[:64] if secret else plain(name) or name
            question, pick = str(picked.get("question") or ""), picked.get("pick")
            if not player or question not in _questions(game.deck) or type(pick) is not int or pick not in (0, 1):
                raise GameError("faltan «question», «pick» y quién vota.")
            conn.execute("INSERT INTO game_picks(chat, game, question, player, name, pick, at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                         "ON CONFLICT(chat, game, question, player) DO UPDATE SET name = excluded.name, "
                         "pick = excluded.pick, at = excluded.at",
                         (chat, kind, question, player, "" if secret else name, pick, iso(now)))
        found: dict[str, list[list[str]]] = {}
        for r in conn.execute("SELECT question, name, pick FROM game_picks WHERE chat = ? AND game = ? ORDER BY at",
                              (chat, kind)):
            found.setdefault(r["question"], [[], []])[r["pick"]].append(r["name"])
    if not secret:
        return {q: {"names": sides} for q, sides in found.items()}
    return {q: {"counts": [len(side) for side in sides]} for q, sides in found.items()
            if sum(map(len, sides)) >= ANONYMOUS_FROM}
