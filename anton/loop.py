"""Anton's clock, a thread in the gateway: the turns it owes a conversation go back into it (ctx.inject_message), each
quiet group with a role gets its round, reminders go out at their minute, each finance group gets its notices and its
Sunday summary, the captain hears about agent limits about to reset unused, and the threads people launched in their
T3 Code come back to the chat that asked (agent.py, on its own thread: a laptop that is off must not hold the rest)."""

from __future__ import annotations

import logging
import threading
import time
from importlib import import_module

from . import agent, bridge, finance, fund, github, group, moderation, project, quota, settings, store, watch

log = logging.getLogger("anton")
TICK = 2
ROUNDS_EVERY = 30
QUOTA_EVERY = 60
FINANCE_RETRY = 30


def start(ctx) -> None:
    unloaded = threading.Event()
    ctx.on_unload(unloaded.set)
    threading.Thread(target=_run, args=(ctx, unloaded), name="anton-loop", daemon=True).start()
    threading.Thread(target=import_module, args=("openai.resources",), name="anton-model-client", daemon=True).start()
    agent.start(ctx.llm.complete, unloaded)
    watch.start(unloaded)
    github.start(unloaded)


def _run(ctx, unloaded: threading.Event) -> None:
    last_rounds = last_quota = finance_from = 0.0
    while not unloaded.wait(settings.seconds("ANTON_TICK", TICK).total_seconds()):
        for step in (lambda: project.tick(settings.now()), lambda: _turns(ctx), _reminders,
                     lambda: moderation.expire(settings.now())):
            try:
                step()
            except Exception:
                log.exception("anton-loop")
        if time.monotonic() - last_rounds >= settings.seconds("ANTON_ROUNDS_EVERY", ROUNDS_EVERY).total_seconds():
            last_rounds = time.monotonic()
            for step in (group.rounds, fund.tick):
                try:
                    step(settings.now())
                except Exception:
                    log.exception("anton-loop: rondas y fondos")
        if time.monotonic() >= finance_from:
            try:
                finance.tick(settings.now())
                finance.sort_shops(ctx.llm.complete)
                delivered = finance.deliver(settings.now())
            except Exception:
                log.exception("anton-loop: finanzas")
                delivered = False
            if not delivered:
                finance_from = time.monotonic() + settings.seconds("ANTON_FINANCE_RETRY", FINANCE_RETRY).total_seconds()
        if time.monotonic() - last_quota >= settings.seconds("ANTON_QUOTA_EVERY", QUOTA_EVERY).total_seconds():
            last_quota = time.monotonic()
            try:
                quota.check(settings.now())
            except Exception:
                log.exception("anton-loop: límites")


def _turns(ctx) -> None:
    now = settings.now()
    with store.connect() as conn:
        due = conn.execute("SELECT t.id, t.chat, t.text, t.expires, s.key FROM turns t LEFT JOIN sessions s "
                           "ON s.chat = t.chat ORDER BY t.id").fetchall()
    for row in due:
        expired = (store.parse(row["expires"]) or now) < now
        if not expired and (not row["key"] or not ctx.inject_message(row["text"], session_key=row["key"])):
            continue
        if expired:
            log.warning("un turno para %s venció sin volver a su chat", row["chat"])
        with store.connect() as conn:
            conn.execute("DELETE FROM turns WHERE id = ?", (row["id"],))


def _reminders() -> None:
    now = settings.now()
    with store.connect() as conn:
        due = conn.execute("SELECT * FROM reminders WHERE at <= ? ORDER BY at", (store.iso(now),)).fetchall()
    for row in due:
        late = now - (store.parse(row["at"]) or now)
        try:
            if late.total_seconds() < 6 * 3600:  # after a long outage an old reminder only confuses
                group.notify(row["chat"], f"⏰ {row['text']}")
        except bridge.BridgeError:
            continue  # WhatsApp is down: it goes out when it is back
        with store.connect() as conn:
            conn.execute("DELETE FROM reminders WHERE id = ?", (row["id"],))
