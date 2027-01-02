"""How Anton sits inside Hermes' WhatsApp gateway.

The bridge hands every message of every group to the adapter. `wire` writes each one to the group's journal before
Hermes keeps only what calls Anton (a mention, «anton», a reply to it), and lets through what Anton handles without
being called: the bridge's own group events (anton_added, anton_removed, anton_history), an exported chat, a voice
note and a vote on one of its polls. `dispatch` (pre_gateway_dispatch) then sorts what reached Hermes, and `context`
(pre_llm_call) ends each turn's prompt with what Anton knows of that chat.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from weakref import WeakValueDictionary

from . import agent, finance, fund, games, github, group, moderation, project, settings, store, voice
from .store import aliases, bare

log = logging.getLogger("anton")

HEADER = "[{name} te escribe en el grupo]"
EVENTS = ("anton_added", "anton_removed", "anton_history")
AUDIO = ("ptt", "audio")
PLACEHOLDER = re.compile(r"^\[(\w+) received\]$")
CALLS_ANTON = re.compile(r"\banton\b")
EXPORTED = re.compile(r"(?i)^(?:whatsapp chat (?:-|with) |chat de whatsapp con )(.+?)\.(?:zip|txt)$")
ADDED_WAIT = 8  # seconds: the group's metadata (subject, admins) settles on WhatsApp's side first
_TASKS: set = set()
_VOTES = asyncio.Lock()
_EARS = ThreadPoolExecutor(max_workers=3, thread_name_prefix="anton-voice")
_VOICE_ORDER: WeakValueDictionary = WeakValueDictionary()
IMAGES_FOR = timedelta(minutes=5)
SAME_ALBUM = timedelta(minutes=1)
IMAGES_KEPT = 8
IMAGES_SHOWN = 4
_IMAGES: dict[str, deque] = {}
NAMES_IMAGE = re.compile(r"\b(?:fotos?|fotito|imagen|imagenes|capturas?|pantallazos?|screenshots?|memes?|afiche|flyer)\b")
POINTS_AT_IT = re.compile(r"\b(?:mira|mirala|miralo|miralas|miralos|ves|revisala|revisalo|leela|leelo|que (?:dice|es|opinas)|esto|"
                          r"eso|ahi)\b")
PENDING_AUDIO = "[audio todavía sin transcribir]"


def wire(_native, adapter) -> None:
    if getattr(adapter, "_anton", False):
        return
    should, send, enqueue, handle = (adapter._should_process_message, adapter.send, adapter._enqueue_text_event,
                                     adapter.handle_message)

    def should_process(data):
        chat = str(data.get("chatId") or "")
        kind = str(data.get("mediaType") or "")
        if not data.get("isGroup"):
            return should(data)
        if kind == "anton_admins":
            with store.connect() as conn:
                store.expire_admins(conn, chat)
            return False
        if kind == "anton_gap":
            _note_gap(chat, data)
            return False
        if kind in EVENTS or kind == "poll_update":
            return True
        body = str(data.get("body") or "").strip()
        placeholder = PLACEHOLDER.match(body)
        try:
            with store.connect() as conn:
                at = datetime.fromtimestamp(int(data.get("timestamp") or 0) or settings.now().timestamp(), timezone.utc)
                store.add_message(conn, chat, at, PENDING_AUDIO if kind in AUDIO else
                                  f"[{placeholder[1]}]" if placeholder else
                                  store.named(conn, chat, body, store.own_ids()),
                                  sender=bare(data.get("senderId")), name=str(data.get("senderName") or ""),
                                  kind=kind or "text", key=str(data.get("messageId") or "") or None)
                store.note_reply(conn, chat, data)
        except Exception:
            log.exception("no pude anotar un mensaje del grupo")
        if kind == "sticker":
            return False
        if kind == "image":
            _keep_image(chat, data)
        if kind in AUDIO or (kind == "document" and store.EXPORT_NAME.search(str(data.get("fileName") or ""))):
            return True
        if finance.on(chat) or project.always_reply(chat):
            return True
        if moderation.answer_to(body) is not None and moderation.waiting(chat, str(data.get("quotedMessageId") or "")):
            return True
        return should(data)

    async def send_and_note(chat_id, content, reply_to=None, metadata=None, **kwargs):
        if isinstance(content, str):
            if content.strip() == _silence_notice():
                content = ""
            elif store.MENTION.search(content):
                with store.connect() as conn:
                    content = store.named(conn, str(chat_id), content, store.own_ids())
        result = await send(chat_id, content, reply_to=reply_to, metadata=metadata, **kwargs)
        if isinstance(content, str) and content.strip():
            store.note_sent(str(chat_id), content)
        return result

    # Hermes joins texts one person sends in a row and queues what reaches a busy chat past the hook: a vote goes
    # straight to `vote` before either, or two quick votes become text no poll has.
    def enqueue_text(event):
        if _kind(event) == "poll_update":
            _spawn(_vote(event))
        elif _answers_moderation(event):
            _spawn(_moderate(event))
        elif _asks_game(event):
            _spawn(_game(event, handle))
        elif _has_audio(event):
            _spawn(_listen(event, handle))
        else:
            enqueue(event)

    async def handle_message(event):
        if _kind(event) == "poll_update":
            _spawn(_vote(event))
        elif _answers_moderation(event):
            _spawn(_moderate(event))
        elif _asks_game(event):
            _spawn(_game(event, handle))
        elif _has_audio(event):
            _spawn(_listen(event, handle))
        else:
            await handle(event)

    adapter._should_process_message, adapter.send = should_process, send_and_note
    adapter._enqueue_text_event, adapter.handle_message = enqueue_text, handle_message
    adapter._anton = True


def _note_gap(chat: str, data: dict) -> None:
    try:
        with store.connect() as conn:
            at = datetime.fromtimestamp(int(data.get("timestamp") or 0) or settings.now().timestamp(), timezone.utc)
            noted = store.add_message(conn, chat, at, store.GAP, sender=bare(data.get("senderId")), name=str(
                data.get("senderName") or ""), kind="gap", key=str(data.get("messageId") or "") or None, source="gap")
        if noted:
            log.warning("falta un mensaje en el historial de %s: WhatsApp no lo descifró", chat)
    except Exception:
        log.exception("no pude anotar un mensaje sin descifrar")


def _recent_images(chat: str) -> list[dict]:
    oldest = settings.now() - IMAGES_FOR
    for where in list(_IMAGES):
        while _IMAGES[where] and _IMAGES[where][0]["at"] < oldest:
            _IMAGES[where].popleft()
        if not _IMAGES[where]:
            del _IMAGES[where]
    return [image for image in _IMAGES.get(chat, ()) if Path(image["path"]).is_file()]


def _keep_image(chat: str, data: dict) -> None:
    _recent_images(chat)
    for path in data.get("mediaUrls") or []:
        _IMAGES.setdefault(chat, deque(maxlen=IMAGES_KEPT)).append({
            "at": settings.now(), "path": str(path), "mime": str(data.get("mime") or "image/jpeg"),
            "sender": bare(data.get("senderId")), "name": str(data.get("senderName") or "alguien")})


def _attach_image(event, chat: str, ids: list[str], text: str) -> str:
    if event.media_urls or getattr(event, "reply_to_message_id", None):
        return ""
    images, mine, said = _recent_images(chat), {bare(i) for i in ids}, store.plain(text)
    own = [i for i in images if i["sender"] in mine]
    if not images or not (NAMES_IMAGE.search(said) or own and POINTS_AT_IT.search(said)):
        return ""
    last = (own or images)[-1]
    album = [i for i in images if i["sender"] == last["sender"] and abs(last["at"] - i["at"]) <= SAME_ALBUM][-IMAGES_SHOWN:]
    event.media_urls, event.media_types = [i["path"] for i in album], [i["mime"] for i in album]
    return (f"\n[Te paso {'la imagen' if len(album) == 1 else f'las {len(album)} imágenes'} que {last['name']} mandó al grupo "
            "hace un momento.]")


def _spawn(coro) -> None:
    task = asyncio.ensure_future(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def _kind(event) -> str:
    return str((getattr(event, "raw_message", None) or {}).get("mediaType") or "")


def _answers_moderation(event) -> bool:
    return moderation.answer_to(event.text) is not None and moderation.waiting(
        str(event.source.chat_id or ""), str(getattr(event, "reply_to_message_id", None) or ""))


async def _moderate(event) -> None:
    chat = str(event.source.chat_id or "")
    try:
        async with _VOTES:
            said = await asyncio.to_thread(moderation.answer, chat, str(event.reply_to_message_id),
                                           moderation.answer_to(event.text), _ids(event.source), settings.now())
        if said:
            await asyncio.to_thread(group.notify, chat, said)
    except Exception:
        log.exception("no pude contar una confirmación")


def _asks_game(event) -> str:
    in_group = str(event.source.chat_id or "").endswith("@g.us") and bool(settings.public_url())
    return games.asked(event.text) if in_group else ""


async def _game(event, handle) -> None:
    try:
        await asyncio.to_thread(group.send_game, str(event.source.chat_id), games.asked(event.text), settings.now())
    except Exception:
        log.exception("no pude mandar un juego")
        await handle(event)


def _ids(source) -> list[str]:
    return [i for i in (getattr(source, "user_id", None), getattr(source, "user_id_alt", None)) if i]


def _captain(ids) -> bool:
    return bool(settings.captain()) and bool(set(aliases(ids)) & set(aliases([settings.captain()])))


async def _vote(event) -> None:
    """In a group the bridge names the poll's author (Anton) as the sender; the tally of this one update names the
    voter."""
    source = event.source
    chat = str(source.chat_id or "")
    native = (getattr(event, "metadata", None) or {}).get("whatsapp_native") or {}
    tally = (native.get("pollUpdate") or {}).get("aggregation") or []
    voter = next((str(v) for option in tally for v in option.get("voters") or []), None)
    voters = [voter] if voter else _ids(source)
    poll = getattr(event, "reply_to_message_id", None)
    if not poll or not voters:
        return
    try:
        async with _VOTES:  # in the order they came: of two votes on one question, the first counts
            option = str(event.text or "").strip()
            if moderation.waiting(chat, poll):
                said = await asyncio.to_thread(moderation.answer, chat, poll, option == moderation.YES, voters,
                                               settings.now()) if voter and option in (moderation.YES, moderation.NO) else ""
            else:
                vote = finance.vote if finance.on(chat) else group.vote
                said = await asyncio.to_thread(vote, chat, poll, option, voters, settings.now())
        if said:
            await asyncio.to_thread(group.notify, chat, said)
    except Exception:
        log.exception("no pude contar un voto")


def _quoted_audio(event) -> list[str]:
    raw = getattr(event, "raw_message", None) or {}
    if raw.get("quotedMediaType") not in AUDIO:
        return []
    quoted = set(raw.get("quotedMediaUrls") or [])
    return [path for path in event.media_urls or [] if path in quoted]


def _has_audio(event) -> bool:
    return event.message_type.value in ("voice", "audio") or bool(_quoted_audio(event))


async def _hear(path: str) -> voice.Heard:
    return await asyncio.get_running_loop().run_in_executor(_EARS, voice.hear, path)


async def _listen(event, handle) -> None:
    chat = str(event.source.chat_id or "")
    turn = _VOICE_ORDER.setdefault(chat, asyncio.Lock())
    async with turn:
        try:
            await _write_audio(event, chat)
        except Exception:
            log.exception("no pude escribir un audio")
    await handle(event)


async def _write_audio(event, chat: str) -> None:
    quoted, said = _quoted_audio(event), str(event.text or "").strip()
    media = [(path, mime) for path, mime in zip(event.media_urls or [], event.media_types or []) if path not in quoted]
    own = event.message_type.value in ("voice", "audio")
    if own:
        said = (await _hear(media[0][0] if media else "")).written()
        media = media[1:]
    event.message_type = type(event.message_type).TEXT if own else event.message_type
    event.media_urls, event.media_types = [path for path, _ in media], [mime for _, mime in media]
    event.text = said
    if own:
        with store.connect() as conn:
            store.write_heard(conn, chat, str(event.message_id or ""), said)
    if quoted:
        before = store.heard_before(chat, str(event.reply_to_message_id or ""))
        event.text = f"{said}\n" + (before.replace("[audio transcrito", "[audio citado transcrito", 1) if before
                                    else (await _hear(quoted[0])).written("audio citado"))


def _skip(reason: str) -> dict:
    return {"action": "skip", "reason": f"anton: {reason}"}


async def dispatch(event=None, gateway=None, session_store=None, **_):
    source = getattr(event, "source", None)
    if source is None or getattr(getattr(source, "platform", None), "value", None) != "whatsapp":
        return None
    try:
        return await _sort(event, source, gateway)
    except Exception:
        log.exception("no pude ordenar un mensaje de WhatsApp")
        return _skip("error")


async def _sort(event, source, gateway):
    chat = str(source.chat_id or "")
    ids = _ids(source)
    kind = _kind(event)
    text = str(event.text or "").strip()
    who = str(getattr(source, "user_name", "") or "")
    if kind == "poll_update":
        _spawn(_vote(event))
        return _skip("voto")
    if kind == "sticker":
        return _skip("sticker")
    if text.startswith("/") or re.match(r"^@\S+\s+/", text):
        # Hermes' own commands (/new, /model, /yolo…) change Anton for everyone: only the captain, only in private
        return None if _captain(ids) and not chat.endswith("@g.us") else _skip("comando")
    if not chat.endswith("@g.us"):
        if kind in EVENTS:
            log.warning("evento %s fuera de un grupo: %s", kind, chat)
            return _skip("evento fuera de un grupo")
        if kind == "document" and (exported := _exported_group(event)):
            return await _private_export(event, chat, ids, exported, who)
        _remember(gateway, source, chat)
        return None
    if kind == "anton_added":
        _spawn(_greet(chat, ids))
        return _skip("agregado a un grupo")
    if kind == "anton_removed":
        group.removed(chat, settings.now())
        finance.stop(chat)
        return _skip("sacado de un grupo")
    if kind == "anton_history" or kind == "document":
        path = text.split("] ", 1)[1] if kind == "anton_history" else str((event.media_urls or [""])[0])
        try:
            result = await asyncio.to_thread(store.import_bundle if kind == "anton_history" else store.import_export,
                                             chat, Path(path))
        except (store.HistoryError, OSError, ValueError) as exc:
            await asyncio.to_thread(group.notify, chat, _unreadable(exc))
            return _skip("historial ilegible")
        _remember(gateway, source, chat)
        return {"action": "rewrite", "text": group.history_turn(result, who or "Alguien")}
    if kind in AUDIO:
        quoted = bare((getattr(event, "raw_message", None) or {}).get("quotedParticipant"))
        if not getattr(event, "reply_to_is_own_message", False) and not CALLS_ANTON.search(store.plain(text)) \
                and quoted not in store.own_ids() and not finance.on(chat) and not project.always_reply(chat):
            return _skip("audio que no llama a Anton")
    _remember(gateway, source, chat)
    with store.connect() as conn:
        text = store.named(conn, chat, text, store.own_ids())
    image = _attach_image(event, chat, ids, text)
    return {"action": "rewrite", "text": f"{HEADER.format(name=who or 'Alguien')}\n{text}{image}"}


def _unreadable(exc: Exception) -> str:
    log.warning("historial ilegible: %s", exc)
    if isinstance(exc, store.HistoryError):
        return f"No pude leer ese chat: {exc}"
    return "No pude leer ese chat. Expórtalo otra vez, sin archivos, y mándamelo."


def _exported_group(event) -> str:
    raw = getattr(event, "raw_message", None) or {}
    name = str(raw.get("fileName") or Path(str((event.media_urls or [""])[0])).name)
    name = re.sub(r"^doc_[0-9a-f]+_", "", name).replace("_", " ")
    m = EXPORTED.match(name)
    return m[1].strip() if m else ""


async def _private_export(event, chat: str, ids: list[str], exported: str, who: str):
    with store.connect() as conn:
        chats = store.groups_of(conn, ids)
        names = {c: store.load(conn, c).get("name") or "" for c in chats}
    target = next((c for c, n in names.items() if store.plain(n) == store.plain(exported)), "")
    if not target:
        await asyncio.to_thread(group.notify, chat, f"Ese es el chat de «{exported}», pero ahí no estamos los "
                                "dos. Agrégame a ese grupo y mándalo allá.")
        return _skip("historial de otro grupo")
    try:
        result = await asyncio.to_thread(store.import_export, target, Path(str((event.media_urls or [""])[0])))
    except (store.HistoryError, OSError, ValueError) as exc:
        await asyncio.to_thread(group.notify, chat, _unreadable(exc))
        return _skip("historial ilegible")
    group.queue_turn(target, group.history_turn(result, who or "Alguien"))
    await asyncio.to_thread(group.notify, chat, f"Ya me llegó el chat de «{names[target]}». Lo leo y les cuento en "
                            "el grupo lo que entendí.")
    return _skip("historial por privado")


def _silence_notice() -> str:
    try:
        from gateway.run_turn import _unexpected_silence_reply
        return _unexpected_silence_reply().strip()
    except Exception:
        return ""


def _remember(gateway, source, chat: str) -> None:
    """The conversation's Hermes session key: a vote, a round or a saved page later comes back to it."""
    try:
        key = gateway._session_key_for_source(source)
    except Exception:
        return
    if key:
        store.remember_session(chat if chat.endswith("@g.us") else store.jid(bare(chat)), key)


async def _greet(chat: str, ids: list[str]) -> None:
    await asyncio.sleep(settings.seconds("ANTON_ADDED_WAIT", ADDED_WAIT).total_seconds())
    try:
        intro = await asyncio.to_thread(finance.add_to_group, chat, ids, settings.now())
        if intro:
            await asyncio.to_thread(group.notify, chat, intro)
    except Exception:
        log.exception("no pude saludar al grupo nuevo")


def context(**_):
    try:
        from gateway.session_context import get_session_env
        if get_session_env("HERMES_SESSION_PLATFORM", "") != "whatsapp":
            return None
        ids = [i for i in (get_session_env("HERMES_SESSION_USER_ID", ""),
                           get_session_env("HERMES_SESSION_USER_ID_ALT", "")) if i]
        chat, name = get_session_env("HERMES_SESSION_CHAT_ID", ""), get_session_env("HERMES_SESSION_USER_NAME", "")
        message = get_session_env("HERMES_SESSION_MESSAGE_ID", "")
        if finance.on(chat):
            parts = [finance.context(chat, name, settings.now()), agent.context(ids, chat, message, settings.now())]
            return {"context": "\n\n".join(p for p in parts if p)}
        parts = [group.context(chat, ids, name, settings.now(), project_mode=project.on(chat)),
                 project.context(chat), fund.context(chat, ids, settings.now()), github.context(chat, ids),
                 agent.context(ids, chat, message, settings.now())]
        return {"context": "\n\n".join(p for p in parts if p)}
    except Exception:  # the turn goes on without it
        log.exception("contexto del turno")
        return None
