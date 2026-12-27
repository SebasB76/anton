"""Hermes' WhatsApp bridge on localhost (bridge.js plus anton/bridge/*.js): what Anton sends on its own, outside a
reply Hermes delivers."""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import settings

log = logging.getLogger("anton")

MESSAGE_LIMIT = 4096
SECONDS_BETWEEN_PARTS = 0.3


class BridgeError(Exception):
    pass


def _call(method: str, path: str, payload: dict | None = None, timeout: float = 20) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = urllib.request.Request(f"{settings.bridge()}/{path.lstrip('/')}", data=body, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        raise BridgeError(f"{exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BridgeError(exc.__class__.__name__) from None
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


def send(chat: str, text: str, mentions: list[str] | None = None) -> list[str]:
    from gateway.platforms.base import BasePlatformAdapter, utf16_len
    keys = []
    for index, part in enumerate(BasePlatformAdapter.truncate_message(text, MESSAGE_LIMIT, utf16_len)):
        if index:
            time.sleep(SECONDS_BETWEEN_PARTS)
        sent = _call("POST", "send", {"chatId": chat, "message": part, **({"mentions": mentions} if mentions else {})})
        keys += sent.get("messageIds") or [str(sent.get("messageId") or "")]
    return [key for key in keys if key]


def poll(chat: str, question: str, options: list[str]) -> str:
    sent = _call("POST", "send-poll", {"chatId": chat, "question": question[:255], "options": options})
    if not sent.get("messageId"):
        raise BridgeError("sin id de encuesta")
    return str(sent["messageId"])


def page(chat: str, text: str, button: str, url: str) -> None:
    """A message with one button that opens `url` inside WhatsApp; the bare link when that cannot go."""
    if url.startswith("https://"):
        try:
            _call("POST", "send-url-button", {"chatId": chat, "text": text, "buttonText": button[:20], "url": url})
            return
        except BridgeError as exc:
            log.warning("botón de página no enviado (%s): va como enlace", exc)
    send(chat, f"{text}\n\n{url}")


def document(chat: str, file: Path, name: str, caption: str) -> None:
    _call("POST", "send-media", {"chatId": chat, "filePath": str(file), "mediaType": "document", "fileName": name,
                                 "caption": caption}, timeout=60)


def group(chat: str) -> dict:
    """The group's subject and participants (anton/bridge/groups.js), each with its ids and admin flag."""
    try:
        return _call("GET", f"anton/group/{chat}")
    except BridgeError as exc:
        log.warning("no supe quién está en %s: %s", chat, exc)
        return {}


def moderate(chat: str, order: dict) -> dict:
    return _call("POST", "anton/moderate", {"chatId": chat, **order}, timeout=40)
