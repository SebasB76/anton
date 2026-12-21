from __future__ import annotations

import logging
from datetime import datetime, timedelta

from . import group, settings
from .store import connect, human, iso, parse

log = logging.getLogger("anton")

DAY = timedelta(days=1)
PLENTY = 0.5
SAME_RESET = timedelta(hours=1)
QUOTA_TURN = ("[Sistema: ahora es {now}, hora de aquí. Se acerca el reinicio semanal de tus límites de agentes de "
              "código, y lo que no uses antes se pierde:\n{lines}\n\n"
              "Escríbele el aviso en español, para que se entienda de un vistazo:\n"
              "1. Un titular con un emoji y en negrita con cuánto le queda y cuándo se reinicia, p. ej. «⏳ **Te queda "
              "77% de Claude y se reinicia el martes a las 18:00**».\n"
              "2. Si son varios límites, una línea por cada uno con lo que le queda y cuándo se reinicia.\n"
              "3. Una recomendación según lo que le queda y el tiempo hasta el reinicio: si le sobra, que le meta "
              "trabajo pesado o lance tareas largas, con el ritmo por día que le alcanza; si va justo, que lo guarde "
              "para lo importante.\n"
              "4. Si un dato se leyó hace más de dos horas, dilo en una línea corta.\n"
              "Nada más: sin saludos ni preguntas.]")


def save(limits, now: datetime) -> dict:
    if not isinstance(limits, list) or not limits:
        raise group.GroupError("falta «limits»: una lista de {agent, name, used, resets_at, read_at}.")
    rows = [_row(item, now) for item in limits]
    with connect() as conn:
        for agent in {r["agent"] for r in rows}:
            names = [r["name"] for r in rows if r["agent"] == agent]
            conn.execute(f"DELETE FROM quotas WHERE agent = ? AND name NOT IN ({','.join('?' * len(names))})",
                         (agent, *names))
        for row in rows:
            old = conn.execute("SELECT * FROM quotas WHERE agent = ? AND name = ?", (row["agent"], row["name"])).fetchone()
            if old and (parse(old["read_at"]) or now) > (parse(row["read_at"]) or now):
                continue
            same = old and abs((parse(old["resets"]) or now) - (parse(row["resets"]) or now)) <= SAME_RESET
            conn.execute("INSERT OR REPLACE INTO quotas(agent, name, used, resets, read_at, warned) VALUES (?, ?, ?, ?, "
                         "?, ?)", (row["agent"], row["name"], row["used"], row["resets"], row["read_at"],
                                   old["warned"] if same else 0))
    return {"limites": listed()}


def _row(item, now: datetime) -> dict:
    if not isinstance(item, dict):
        raise group.GroupError("cada límite es un objeto {agent, name, used, resets_at, read_at}.")
    agent, name = str(item.get("agent") or "").strip()[:40], str(item.get("name") or "").strip()[:40]
    resets, read_at = parse(item.get("resets_at")), parse(item.get("read_at") or iso(now))
    try:
        used = float(item.get("used"))
    except (TypeError, ValueError):
        used = -1.0
    if not agent or not name or resets is None or read_at is None or not 0 <= used <= 1:
        raise group.GroupError(f"límite incompleto: {item}. «used» va de 0 a 1 y las fechas en ISO 8601.")
    return {"agent": agent, "name": name, "used": used, "resets": iso(resets), "read_at": iso(read_at)}


def listed() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM quotas ORDER BY agent, name").fetchall()
    return [{"agent": r["agent"], "name": r["name"], "left": round(1 - r["used"], 4), "resets_at": r["resets"],
             "read_at": r["read_at"], "warned_days_before": r["warned"] or None} for r in rows]


def check(now: datetime) -> None:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM quotas ORDER BY agent, name").fetchall()
    due = []
    for row in rows:
        resets = parse(row["resets"])
        if resets is None or resets <= now:
            continue
        days = -((now - resets) // DAY)
        if days > 3 or (row["warned"] and row["warned"] <= days) or (days == 3 and 1 - row["used"] < PLENTY):
            continue
        due.append((row, days))
    if not due:
        return
    try:
        chat = group.captain_chat()
    except group.GroupError as exc:
        log.warning("aviso de límites sin enviar: %s", exc)
        return
    tz = settings.tz()
    lines = [f"• {row['agent']}, {row['name']}: le queda {round((1 - row['used']) * 100)}%, se reinicia el "
             f"{human(parse(row['resets']), tz)} (en {_left(parse(row['resets']) - now)}). Dato leído el "
             f"{human(parse(row['read_at']), tz)}." for row, _ in due]
    group.queue_turn(chat, QUOTA_TURN.format(now=human(now, tz), lines="\n".join(lines)))
    with connect() as conn:
        for row, days in due:
            conn.execute("UPDATE quotas SET warned = ? WHERE agent = ? AND name = ?", (days, row["agent"], row["name"]))


def _left(span: timedelta) -> str:
    hours = int(span.total_seconds() // 3600)
    if hours < 24:
        return f"{hours} h" if hours else "menos de una hora"
    return f"{hours // 24} {'día' if hours < 48 else 'días'} y {hours % 24} h"
