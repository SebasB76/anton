from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

from . import finance, github, group, settings
from .group import GroupError
from .store import WEEKDAYS, aliases, connect, iso, load, parse, plain

SCHEDULE_KINDS = ("daily", "weekdays", "days", "interval")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
MAX_REPOS = 20
MAX_ITEMS = 15
MAX_SCHEDULES = 10
CATCH_UP_SECONDS = 6 * 3600
DAY_NAMES = {
    "0": 0, "lun": 0, "lunes": 0, "mon": 0, "monday": 0,
    "1": 1, "mar": 1, "martes": 1, "tue": 1, "tuesday": 1,
    "2": 2, "mie": 2, "miercoles": 2, "wed": 2, "wednesday": 2,
    "3": 3, "jue": 3, "jueves": 3, "thu": 3, "thursday": 3,
    "4": 4, "vie": 4, "viernes": 4, "fri": 4, "friday": 4,
    "5": 5, "sab": 5, "sabado": 5, "sat": 5, "saturday": 5,
    "6": 6, "dom": 6, "domingo": 6, "sun": 6, "sunday": 6,
}
DEFAULT_FOCUS = "Revisar avances en repos, hilos y pendientes del proyecto"
UPDATE_TURN = (
    "[Sistema: seguimiento programado del proyecto «{name}» ({schedule}). "
    "Enfoque de esta revisión: {focus}. "
    "Revisa los repos vinculados con `github`, los hilos recientes en tu contexto, los mensajes del grupo o la web "
    "si hace falta, y publica una actualización corta y accionable en español («tú» de Guayaquil): qué avanzó, "
    "qué está trabado y el siguiente paso concreto. {quiet}]"
)


@contextmanager
def _changing():
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def is_captain(ids: list[str]) -> bool:
    return bool(settings.captain()) and bool(set(aliases(ids)) & set(aliases([settings.captain()])))


def _require_captain(ids: list[str]) -> None:
    if not is_captain(ids):
        raise GroupError("solo el capitán puede cambiar el modo proyecto de este grupo.")


def _data(conn: sqlite3.Connection, chat: str) -> dict | None:
    row = conn.execute("SELECT data FROM projects WHERE chat = ?", (chat,)).fetchone()
    return json.loads(row["data"]) if row else None


def _save(conn: sqlite3.Connection, chat: str, data: dict) -> None:
    conn.execute(
        "INSERT INTO projects(chat, data) VALUES (?, ?) ON CONFLICT(chat) DO UPDATE SET data = excluded.data",
        (chat, json.dumps(data, ensure_ascii=False)),
    )


def on(chat: str) -> bool:
    if not chat or not chat.endswith("@g.us"):
        return False
    with connect() as conn:
        data = _data(conn, chat)
    return bool(data and data.get("enabled"))


def always_reply(chat: str) -> bool:
    if not chat or not chat.endswith("@g.us"):
        return False
    with connect() as conn:
        data = _data(conn, chat)
    return bool(data and data.get("enabled") and data.get("always_reply"))


def defaults(chat: str) -> dict:
    if not chat or not chat.endswith("@g.us"):
        return {}
    with connect() as conn:
        data = _data(conn, chat)
    if not data or not data.get("enabled"):
        return {}
    return {"repos": list(data.get("repos") or []), "t3_project": str(data.get("t3_project") or "")}


def _clean_text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _clean_items(values, limit: int = 300) -> list[str]:
    if not isinstance(values, list):
        raise GroupError("pasa una lista de textos.")
    out = []
    for item in values:
        if isinstance(item, dict):
            label = _clean_text(item.get("label") or item.get("title") or "", 80)
            url = _clean_text(item.get("url") or item.get("text") or "", limit)
            text = f"{label}: {url}" if label and url else (url or label)
        else:
            text = _clean_text(item, limit)
        if text and text not in out:
            out.append(text)
    return out[:MAX_ITEMS]


def _clean_repos(values) -> list[str]:
    if not isinstance(values, list):
        raise GroupError("«repos» es una lista de repos de GitHub (dueño/repo).")
    out = []
    for item in values:
        raw = str(item or "").strip()
        if not raw:
            continue
        repo, _ = github.parse(raw)
        if repo not in out:
            out.append(repo)
    return out[:MAX_REPOS]


def _clean_days(values) -> list[int]:
    if not isinstance(values, list) or not values:
        raise GroupError("elige al menos un día de la semana (lunes a domingo o 0 a 6).")
    out = set()
    for item in values:
        key = str(item) if isinstance(item, int) and not isinstance(item, bool) else plain(item)
        if key not in DAY_NAMES:
            raise GroupError(f"no reconozco el día «{item}». Usa lunes a domingo o números de 0 a 6.")
        out.add(DAY_NAMES[key])
    return sorted(out)


def _clean_time(value) -> str:
    text = str(value or "").strip()
    if not TIME_RE.match(text):
        raise GroupError("la hora va en formato HH:MM de 24 horas, como 09:00 o 18:30.")
    return text


def _clean_interval(value) -> float:
    if isinstance(value, bool):
        raise GroupError("«every_hours» debe ser un número entre 0.5 y 168.")
    try:
        hours = float(value)
    except (TypeError, ValueError):
        raise GroupError("«every_hours» debe ser un número entre 0.5 y 168.") from None
    if not 0.5 <= hours <= 168:
        raise GroupError("«every_hours» debe ser un número entre 0.5 y 168.")
    return round(hours, 2)


def _initial_slot(kind: str, at_time: str, now: datetime) -> str:
    if kind == "interval":
        return ""
    local = now.astimezone(settings.tz())
    hh, mm = map(int, at_time.split(":"))
    target = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return local.strftime("%Y-%m-%d") if local >= target else ""


def _build_schedule(spec: dict, schedule_id: int, now: datetime) -> dict:
    if not isinstance(spec, dict):
        raise GroupError("cada seguimiento debe ser un objeto con kind y horario.")
    kind = str(spec.get("kind") or spec.get("schedule_kind") or "").strip().lower()
    if kind not in SCHEDULE_KINDS:
        raise GroupError(f"el tipo de seguimiento es uno de: {', '.join(SCHEDULE_KINDS)}.")
    at_time = "" if kind == "interval" else _clean_time(spec.get("time"))
    days = _clean_days(spec.get("days")) if kind == "days" else []
    every_hours = _clean_interval(spec.get("every_hours")) if kind == "interval" else None
    focus = _clean_text(spec.get("focus") or DEFAULT_FOCUS, 500)
    quiet = spec.get("quiet_if_nothing", True)
    if not isinstance(quiet, bool):
        raise GroupError("«quiet_if_nothing» es true o false.")
    enabled = spec.get("enabled", True)
    if not isinstance(enabled, bool):
        raise GroupError("«enabled» es true o false.")
    return {
        "id": schedule_id,
        "kind": kind,
        "time": at_time,
        "days": days,
        "every_hours": every_hours,
        "focus": focus,
        "quiet_if_nothing": quiet,
        "enabled": enabled,
        "created_at": iso(now),
        "last_slot": _initial_slot(kind, at_time, now),
        "last_run_at": "",
    }


def _describe_schedule(sched: dict) -> str:
    kind = sched.get("kind")
    if kind == "daily":
        when = f"todos los días a las {sched['time']}"
    elif kind == "weekdays":
        when = f"de lunes a viernes a las {sched['time']}"
    elif kind == "days":
        names = ", ".join(WEEKDAYS[d] for d in sched.get("days") or [])
        when = f"{names} a las {sched['time']}"
    else:
        hours = sched.get("every_hours")
        shown = int(hours) if float(hours).is_integer() else hours
        when = f"cada {shown} {'hora' if shown == 1 else 'horas'}"
    mode = "solo si hay novedades" if sched.get("quiet_if_nothing", True) else "siempre avisa"
    return f"#{sched['id']} ({when}; {mode}): {sched.get('focus') or DEFAULT_FOCUS}"


def _base_record(data: dict | None, now: datetime) -> dict:
    base = dict(data) if data else {}
    base.setdefault("enabled", False)
    base.setdefault("name", "")
    base.setdefault("focus", "")
    base.setdefault("repos", [])
    base.setdefault("t3_project", "")
    base.setdefault("links", [])
    base.setdefault("notes", [])
    base.setdefault("always_reply", True)
    base.setdefault("schedules", [])
    base.setdefault("next_schedule_id", 1)
    base.setdefault("updated_at", iso(now))
    base.setdefault("updated_by", "")
    return base


def _apply_fields(data: dict, payload: dict, now: datetime, *, enabling: bool = False, existed: bool = False) -> list[str]:
    if "name" in payload and payload["name"] is not None:
        data["name"] = _clean_text(payload["name"], 120)
    if "focus" in payload and payload["focus"] is not None:
        data["focus"] = _clean_text(payload["focus"], 1000)
    if "t3_project" in payload and payload["t3_project"] is not None:
        data["t3_project"] = _clean_text(payload["t3_project"], 120)
    if "always_reply" in payload and payload["always_reply"] is not None:
        if not isinstance(payload["always_reply"], bool):
            raise GroupError("«always_reply» es true o false.")
        data["always_reply"] = payload["always_reply"]
    elif enabling and not existed:
        data["always_reply"] = True

    bound_repos: list[str] = []
    if "repos" in payload and payload["repos"] is not None:
        data["repos"] = _clean_repos(payload["repos"])
        bound_repos = list(data["repos"])
    if payload.get("add_repos"):
        added = _clean_repos(payload["add_repos"])
        for repo in added:
            if repo not in data["repos"] and len(data["repos"]) < MAX_REPOS:
                data["repos"].append(repo)
            if repo not in bound_repos:
                bound_repos.append(repo)
    if payload.get("remove_repos"):
        drop = set(_clean_repos(payload["remove_repos"]))
        data["repos"] = [r for r in data["repos"] if r not in drop]

    if "links" in payload and payload["links"] is not None:
        data["links"] = _clean_items(payload["links"])
    if payload.get("add_links"):
        for item in _clean_items(payload["add_links"]):
            if item not in data["links"] and len(data["links"]) < MAX_ITEMS:
                data["links"].append(item)
    if payload.get("remove_links"):
        drop = {plain(x) for x in _clean_items(payload["remove_links"])}
        data["links"] = [x for x in data["links"] if plain(x) not in drop]

    if "notes" in payload and payload["notes"] is not None:
        data["notes"] = _clean_items(payload["notes"])
    if payload.get("add_notes"):
        for item in _clean_items(payload["add_notes"]):
            if item not in data["notes"] and len(data["notes"]) < MAX_ITEMS:
                data["notes"].append(item)
    if payload.get("remove_notes"):
        drop = {plain(x) for x in _clean_items(payload["remove_notes"])}
        data["notes"] = [x for x in data["notes"] if plain(x) not in drop]

    if "schedules" in payload and payload["schedules"] is not None:
        specs = payload["schedules"]
        if not isinstance(specs, list) or len(specs) > MAX_SCHEDULES:
            raise GroupError(f"«schedules» es una lista de hasta {MAX_SCHEDULES} seguimientos.")
        built = []
        next_id = int(data.get("next_schedule_id") or 1)
        for spec in specs:
            built.append(_build_schedule(spec, next_id, now))
            next_id += 1
        data["schedules"] = built
        data["next_schedule_id"] = next_id

    if payload.get("add_schedule"):
        if len(data["schedules"]) >= MAX_SCHEDULES:
            raise GroupError(f"ya hay {MAX_SCHEDULES} seguimientos en este grupo; borra uno primero.")
        next_id = int(data.get("next_schedule_id") or 1)
        data["schedules"].append(_build_schedule(payload["add_schedule"], next_id, now))
        data["next_schedule_id"] = next_id + 1

    if payload.get("remove_schedule_id") is not None:
        target_id = int(payload["remove_schedule_id"])
        before = len(data["schedules"])
        data["schedules"] = [s for s in data["schedules"] if s["id"] != target_id]
        if len(data["schedules"]) == before:
            raise GroupError("no hay un seguimiento con ese id en este grupo.")

    return bound_repos


def _public_view(data: dict | None, group_data: dict, *, session_ready: bool | None = None) -> dict:
    if not data:
        out = {
            "enabled": False,
            "name": group_data.get("name") or "",
            "focus": group_data.get("description") or "",
            "repos": [],
            "t3_project": "",
            "links": [],
            "notes": [],
            "always_reply": False,
            "schedules": [],
        }
    else:
        out = {
            "enabled": bool(data.get("enabled")),
            "name": data.get("name") or group_data.get("name") or "",
            "focus": data.get("focus") or group_data.get("description") or "",
            "repos": list(data.get("repos") or []),
            "t3_project": data.get("t3_project") or "",
            "links": list(data.get("links") or []),
            "notes": list(data.get("notes") or []),
            "always_reply": bool(data.get("always_reply")),
            "schedules": [
                {
                    "id": s["id"],
                    "kind": s["kind"],
                    "time": s.get("time") or "",
                    "days": s.get("days") or [],
                    "every_hours": s.get("every_hours"),
                    "focus": s.get("focus") or "",
                    "quiet_if_nothing": bool(s.get("quiet_if_nothing", True)),
                    "enabled": bool(s.get("enabled", True)),
                    "last_run_at": s.get("last_run_at") or None,
                }
                for s in data.get("schedules") or []
            ],
        }
    if session_ready is not None:
        out["session_ready"] = session_ready
    return out


def _grant_repos(chat: str, repos: list[str]) -> None:
    for repo in repos:
        github.grant_chat(chat, repo)


def answer(chat: str, args: dict, ids: list[str], name: str, now: datetime) -> dict:
    action = str(args.get("action") or "status").strip().lower()
    if action == "status":
        with connect() as conn:
            return _public_view(_data(conn, chat), load(conn, chat))
    _require_captain(ids)
    if finance.on(chat):
        raise GroupError("este grupo lleva finanzas; el modo proyecto va en otro grupo.")
    bound: list[str] = []
    with _changing() as conn:
        existing = _data(conn, chat)
        group_data = load(conn, chat)
        data = _base_record(existing, now)
        if action == "enable":
            data["enabled"] = True
            bound = _apply_fields(data, args, now, enabling=True, existed=existing is not None)
            msg = "Modo proyecto prendido en este grupo. Dilo en una línea."
        elif action == "disable":
            data["enabled"] = False
            msg = "Modo proyecto apagado en este grupo. Dilo en una línea."
        elif action == "update":
            if not data.get("enabled"):
                raise GroupError("el modo proyecto está apagado en este grupo. Préndelo primero.")
            bound = _apply_fields(data, args, now)
            msg = "Listo, actualicé el canal de proyecto. Dilo en una línea."
        elif action == "schedule_add":
            if not data.get("enabled"):
                raise GroupError("el modo proyecto está apagado en este grupo. Préndelo primero.")
            spec = {
                "kind": args.get("schedule_kind"),
                "time": args.get("time"),
                "days": args.get("days"),
                "every_hours": args.get("every_hours"),
                "focus": args.get("schedule_focus") or args.get("focus"),
                "quiet_if_nothing": args.get("quiet_if_nothing", True),
            }
            _apply_fields(data, {"add_schedule": spec}, now)
            msg = "Seguimiento programado. Dilo en una línea."
        elif action == "schedule_remove":
            if not data.get("enabled"):
                raise GroupError("el modo proyecto está apagado en este grupo.")
            if args.get("schedule_id") is None:
                raise GroupError("falta «schedule_id».")
            _apply_fields(data, {"remove_schedule_id": args["schedule_id"]}, now)
            msg = "Seguimiento borrado. Dilo en una línea."
        else:
            raise GroupError(f"no conozco la acción «{action}».")
        data["updated_at"] = iso(now)
        data["updated_by"] = name or "el capitán"
        _save(conn, chat, data)
        view = _public_view(data, group_data)
    _grant_repos(chat, bound)
    return {**view, "message": msg}


def admin_configure(chat: str, body: dict, now: datetime) -> dict:
    if finance.on(chat):
        raise GroupError("este grupo lleva finanzas; el modo proyecto va en otro grupo.")
    enabled = body.get("enabled", True)
    if not isinstance(enabled, bool):
        raise GroupError("«enabled» es true o false.")
    with _changing() as conn:
        existing = _data(conn, chat)
        group_data = load(conn, chat)
        data = _base_record(existing, now)
        data["enabled"] = enabled
        bound = _apply_fields(data, body, now, enabling=enabled, existed=existing is not None)
        data["updated_at"] = iso(now)
        data["updated_by"] = "admin"
        _save(conn, chat, data)
        has_session = conn.execute("SELECT 1 FROM sessions WHERE chat = ?", (chat,)).fetchone() is not None
        view = _public_view(data, group_data, session_ready=has_session)
    _grant_repos(chat, bound)
    return view


def context(chat: str) -> str:
    if not chat or not chat.endswith("@g.us"):
        return ""
    with connect() as conn:
        data = _data(conn, chat)
        if not data or not data.get("enabled"):
            return ""
        group_data = load(conn, chat)
    name = data.get("name") or group_data.get("name") or "este proyecto"
    focus = data.get("focus") or group_data.get("description") or ""
    repos = data.get("repos") or []
    t3_project = data.get("t3_project") or ""
    links = data.get("links") or []
    notes = data.get("notes") or []
    schedules = [s for s in data.get("schedules") or [] if s.get("enabled", True)]

    lines = ["PROJECT (canal de proyecto activo):", f"- Proyecto: {name}"]
    if focus:
        lines.append(f"- Enfoque: {focus}")
    if group_data.get("description") and data.get("focus") and plain(data["focus"]) != plain(group_data["description"]):
        lines.append(f"- Descripción de WhatsApp: {group_data['description']}")
    lines.append("- Repos vinculados: " + (", ".join(repos) if repos else "(ninguno todavía)"))
    if t3_project:
        lines.append(f"- Proyecto de T3 Code por defecto: {t3_project}")
    if links:
        lines.append("- Enlaces fijados: " + " | ".join(links))
    if notes:
        lines.append("- Notas fijadas: " + " | ".join(notes))
    lines.append(
        "- Respuesta en el canal: "
        + ("respondes sin que te mencionen (@Anton no hace falta)."
           if data.get("always_reply") else "respondes solo cuando te mencionan o responden a un mensaje tuyo.")
    )
    if schedules:
        lines.append("- Seguimientos programados: " + "; ".join(_describe_schedule(s) for s in schedules))
    lines.append(
        "- Reglas de este canal: usa los repos y el proyecto de T3 Code por defecto sin preguntar otra vez. "
        "No hagas bienvenida de grupo social ni pidas historial exportado, cargos, encuestas de permisos ni página "
        "de configuración. Responde directo, conciso, en «tú» de Guayaquil, bajando la carga mental: estado claro, "
        "bloqueos y siguiente paso concreto."
    )
    return "\n".join(lines)


def _schedule_due(sched: dict, now: datetime, tz) -> tuple[bool, str | None]:
    kind = sched.get("kind")
    local = now.astimezone(tz)
    today = local.strftime("%Y-%m-%d")
    if kind == "interval":
        hours = float(sched.get("every_hours") or 0)
        if hours <= 0:
            return False, None
        anchor = parse(sched.get("last_run_at")) or parse(sched.get("created_at")) or now
        if now - anchor >= timedelta(hours=hours):
            return True, today
        return False, None
    if sched.get("last_slot") == today:
        return False, None
    if kind == "weekdays" and local.weekday() >= 5:
        return False, None
    if kind == "days" and local.weekday() not in (sched.get("days") or []):
        return False, None
    at_time = str(sched.get("time") or "")
    if not TIME_RE.match(at_time):
        return False, None
    hh, mm = map(int, at_time.split(":"))
    target = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if local < target:
        return False, None
    if (local - target).total_seconds() >= CATCH_UP_SECONDS:
        return False, today
    return True, today


def tick(now: datetime) -> list[str]:
    tz = settings.tz()
    queued: list[tuple[str, str]] = []
    with _changing() as conn:
        rows = conn.execute(
            "SELECT p.chat, p.data, g.data AS group_data, s.key AS session_key "
            "FROM projects p LEFT JOIN groups g ON g.chat = p.chat LEFT JOIN sessions s ON s.chat = p.chat"
        ).fetchall()
        for row in rows:
            chat = row["chat"]
            data = json.loads(row["data"])
            group_data = json.loads(row["group_data"]) if row["group_data"] else {}
            if not data.get("enabled") or group_data.get("left_at") or not row["session_key"]:
                continue
            dirty = False
            name = data.get("name") or group_data.get("name") or "este proyecto"
            for sched in data.get("schedules") or []:
                if not sched.get("enabled", True):
                    continue
                due, slot = _schedule_due(sched, now, tz)
                if not due:
                    if slot and sched.get("last_slot") != slot:
                        sched["last_slot"] = slot
                        dirty = True
                    continue
                sched["last_slot"] = slot or ""
                sched["last_run_at"] = iso(now)
                dirty = True
                quiet = (
                    "Si no hay novedades reales ni nada que destrabar, responde exactamente [SILENT] y nada más."
                    if sched.get("quiet_if_nothing", True)
                    else "Aunque no haya novedades, envía un estado breve en 2 o 3 líneas."
                )
                queued.append((
                    chat,
                    UPDATE_TURN.format(
                        name=name,
                        schedule=_describe_schedule(sched),
                        focus=sched.get("focus") or DEFAULT_FOCUS,
                        quiet=quiet,
                    ),
                ))
            if dirty:
                _save(conn, chat, data)
    for chat, text in queued:
        group.queue_turn(chat, text)
    return [chat for chat, _ in queued]


def status(conn: sqlite3.Connection, chat: str) -> dict | None:
    data = _data(conn, chat)
    if data is None:
        return None
    has_session = conn.execute("SELECT 1 FROM sessions WHERE chat = ?", (chat,)).fetchone() is not None
    return {
        "enabled": bool(data.get("enabled")),
        "name": data.get("name") or "",
        "repos": list(data.get("repos") or []),
        "t3_project": data.get("t3_project") or "",
        "always_reply": bool(data.get("always_reply")),
        "session_ready": has_session,
        "schedules": [
            {
                "id": s["id"],
                "kind": s["kind"],
                "time": s.get("time") or "",
                "days": s.get("days") or [],
                "every_hours": s.get("every_hours"),
                "quiet_if_nothing": bool(s.get("quiet_if_nothing", True)),
                "enabled": bool(s.get("enabled", True)),
                "last_run_at": s.get("last_run_at") or None,
            }
            for s in data.get("schedules") or []
        ],
    }
