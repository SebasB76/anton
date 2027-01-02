"""Anton end to end: the real Hermes gateway with the anton plugin, `python3 -m anton.setup` as the container runs it,
a stand-in WhatsApp bridge and a scripted model. Everything goes in through the bridge and out through it, the way
WhatsApp would see it."""

from __future__ import annotations

import base64
import contextlib
import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
import yaml

from tests.e2e.bank_mail import Mailbox, three_months
from tests.e2e.fakes import FakeGitHub, FakeGroq, FakeT3, FakeWhatsApp, FakeX, ScriptedLLM
from tests.e2e.hermes_harness import bundled_locales, find_hermes, share_installed_tools

REPO = Path(__file__).resolve().parents[2]
TZ = ZoneInfo("America/Guayaquil")
GROUP, PASEO = "120363000000000077@g.us", "120363000000000088@g.us"
FINANCE = "120363000000000055@g.us"
MARTA, CAMILA, LEO, MATEO, CAPTAIN = (f"5939700000{i:02d}@s.whatsapp.net" for i in (1, 2, 3, 4, 9))
ADMIN_KEY = "e2e-admin-key-0123456789abcdef"
PUBLIC = "https://anton.test"
EXPORTED_CHAT = "\n".join([
    "[1/11/26, 10:00:00] Marta: Buenos días, el lunes es el examen",
    "[2/11/26, 19:03:00] Mateo: qué había de tarea?",
    "[3/11/26, 19:10:00] Sofi: qué había de tarea??",
    "seguro era el taller",
    "[4/11/26, 07:30:00] Marta: Taller 4, página 82",
    "[5/11/26, 21:00:00] Camila: ¿y el paseo cuándo?",
    "[6/11/26, 21:05:00] Mateo: <Multimedia omitido>"])

LONG_TEXT = "\n\n".join([
    *(f"Sección {n}\n" + "\n".join(f"- Punto {n}.{i}: la página del paseo quedó revisada, con su enlace." for i in range(9))
      for n in range(9)),
    "```\n" + "\n".join(f"paso_{i} = revisar_la_pagina_del_paseo({i})" for i in range(60)) + "\n```",
    " ".join(f"Frase {i} de un párrafo largo sin saltos de línea." for i in range(150)),
    "Fin del informe."])


def flatten(content) -> str:
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return content if isinstance(content, str) else ""


def _json(raw):
    for _ in range(3):
        if isinstance(raw, str) and (m := re.match(r'^<untrusted_tool_result[^>]*>\n.*?\n\n(.*)\n</untrusted_tool_result>$',
                                                   raw, re.S)):
            raw = m[1]
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return raw
        if isinstance(raw, dict) and set(raw) <= {"result", "content"} and isinstance(raw.get("result"), str):
            raw = raw["result"]
            continue
        return raw
    return raw


def _call(name: str, /, **args) -> dict:
    return {"tool_calls": [(name, args)]}


class Script:
    """Answers like a model would, from what Hermes sends: the latest user message (Anton's context follows it), and
    the results of the tools it already called in this turn."""

    def __init__(self):
        self.next_minute = ""
        self.t3 = ""
        self.shops: list[str] = []
        self.fund: list[dict] = []

    def __call__(self, req: dict) -> dict:
        messages = req.get("messages") or []
        system = "\n".join(flatten(m.get("content")) for m in messages if m.get("role") == "system")
        users = [i for i, m in enumerate(messages) if m.get("role") == "user"]
        if system.startswith("Ordenas comercios"):
            shops = json.loads(flatten(messages[users[-1]].get("content")))
            self.shops += shops.values()
            return {"content": "```json\n" + json.dumps({n: "supermercado" if name == "Comercial Prueba" else "No sé"
                                                         for n, name in shops.items()}) + "\n```"}
        if system.startswith("Resumes para un grupo de WhatsApp"):
            return {"content": "Quedó el informe del paseo. Falta fusionar https://paseo.example.test/pr/7."}
        if "Eres **Anton**" not in system or not users:
            return {"content": "Conversación con Anton"}  # auxiliary calls (titles and the like)
        turn = messages[users[-1] + 1:]
        text = flatten(messages[users[-1]].get("content"))
        called = [c["function"]["name"] for m in turn if m.get("role") == "assistant" for c in m.get("tool_calls") or []]
        results = [flatten(m.get("content")) for m in turn if m.get("role") == "tool"]
        said = text.split("\nAhora: ")[0]
        if "te pasó el historial del grupo" in said:
            steps = [("group_history", {}), ("group_history", {"query": "tarea"}),
                     ("group_update", {"changes": [
                         {"kind": "brain", "value": "El curso: Marta es la profe; Mateo y Sofi preguntan la tarea."},
                         {"kind": "role_propose", "value": "Avisar tareas y exámenes", "note": "preguntan la tarea"},
                         {"kind": "role_propose", "value": "Sacar adelante el paseo", "note": "sin fecha"}]}),
                     ("group_page", {"kind": "config"})]
            if len(called) < len(steps):
                return _call(steps[len(called)][0], **steps[len(called)][1])
            stats, found = _json(results[0]), _json(results[1])
            return {"content": f"Listo. Esto entendí: son {stats['mensajes_total']} mensajes; preguntaron "
                               f"{found['encontrados']} veces por la tarea. Puedo encargarme de:\n1. Avisar tareas y "
                               "exámenes\n2. Sacar adelante el paseo\nProfe Marta, te mandé la página por privado."}
        if "[Sistema: en la encuesta" in said:
            return {"content": "Modo yolo activado 🚀 Se apaga con «@Anton modo normal»." if "aplicado" in said
                    else "Queda como estaba."}
        if "[Sistema: ronda" in said:
            return {"content": "Leo, la tarea es el Taller 4." if "alguien sabe qué había de tarea" in text else "[SILENT]"}
        if order := re.search(r"fondo (\{.*\})", said):
            if not called:
                return _call("group_fund", **json.loads(order[1]))
            self.fund.append(_json(results[-1]))
            return {"content": "Así va el fondo."}
        if "qué sabes de las cuotas" in said:
            own = text.split("Sus cuotas, ", 1)[-1] if "Sus cuotas, " in text else text.split("Fondo del grupo: ", 1)[-1]
            return {"content": own.split("\n\n")[0] if "Sus cuotas, " in text or "Fondo del grupo: " in text else "Sin fondo."}
        if "modo yolo" in said:
            if not called:
                return _call("group_update", changes=[{"kind": "mode", "value": "yolo"}])
            return {"content": "Le pregunté a los admins con una encuesta." if _json(results[-1]).get("propuesta")
                    else "Modo yolo 🚀"}
        if "arma el calendario" in said:
            if not called:
                return _call("group_page", kind="page", title="Calendario del curso", sections=[
                    {"type": "calendar", "title": "Fechas", "items": [{"date": "2026-12-14", "text": "Examen"}]}])
            return {"content": "Ahí está el calendario."}
        if "mándanos un juego" in said:
            if not called:
                return _call("group_page", kind="games")
            return {"content": "Suerte."}
        if "pon el dino en el arcade" in said:
            return {"content": "Eso va al arcade."}
        if "el dino" in said and "va ganando" not in said:
            return {"content": "Ya va en camino: el hilo está terminando el juego."}
        if "quién va ganando" in said:
            return {"content": "Ranking de " + text.split("Ranking de ", 1)[1].split("\n\nLo que se dijo")[0]}
        if "crónica para imprimir" in said:
            if not called:
                return _call("skill_view", name="anton", file_path="assets/document.html")
            design = _json(results[0])["content"]
            sheet = re.search(r'<section class="sheet" id="certificado">.*?</section>', design, re.S)[0]
            if len(called) == 1:
                return _call("group_document", title="Crónica: 5to B", sheets=f"<style>p {{}}</style>{sheet}")
            if len(called) == 2:
                return _call("group_document", title="Crónica: 5to B", sheets=f"{sheet}<script></script></section>")
            if len(called) == 3:
                return _call("group_document", title="Crónica: 5to B", sheets=sheet, text="La crónica del curso")
            return {"content": f"Ahí está la crónica. {[*map(_json, results[1:3])]}"}
        if "cuánto saqué" in said:
            if not called:
                return _call("group_dm", person="Mateo", text="Tu nota del taller 3 es 8/10.")
            return {"content": "Mateo, las notas no van en el grupo: te escribí por privado."}
        if "avísale al grupo del paseo" in said:
            if not called:
                return _call("group_relay", target="paseo", text="La reunión es el viernes.")
            return {"content": "Listo, avisé en el grupo del paseo."}
        if "recuérdame" in said:
            if not called:
                return _call("group_remind", text="Leo, ¿ya pagaste la cuota?", at=[self.next_minute])
            return {"content": _json(results[-1]).get("message") or _json(results[-1]).get("error")}
        if "recuérdanos" in said:
            if not called:
                return _call("group_remind", text="Traer la cuota del paseo", at=[self.next_minute])
            return {"content": _json(results[-1]).get("message") or _json(results[-1]).get("error")}
        if "[Sistema: @codexlead publicó en X" in said:
            posts = said.split("\n\nEn este chat")[0]
            hit = next((line for line in posts.splitlines() if "reset" in line.lower()), "")
            return {"content": f"🔔 Reset de Codex: {hit}" if hit else "[SILENT]"}
        if "Se acerca el reinicio semanal" in said:
            return {"content": "⏳ **Aviso de límites**\n" + said.split(":\n", 1)[1].split("\n\nEscríbele")[0]}
        if "cuál es tu cuenta de github" in said:
            if not called:
                return _call("github")
            return {"content": json.dumps(_json(results[-1]))}
        if "github.com/" in said or "del repo grupo/" in said:
            link = (re.search(r"https://github\.com/[^\s,]+", said) or re.search(r"grupo/\w+", said))[0]
            path = re.search(r"archivo (\S+)", said)
            asked = {"link": link, **({"path": path[1]} if path else {})}
            if not called:
                return _call("github", **asked)
            done = _json(results[-1])
            if done.get("page", 0) < done.get("pages", 0):
                return _call("github", **asked, page=done["page"] + 1)
            return {"content": done.get("error") or f"Leí {len(called)} página(s): {done['text'][-700:]}"}
        if "ya hubo reset" in said:
            if not called:
                return _call("x_watch", action="check", account="codexlead")
            return {"content": json.dumps(_json(results[-1]), ensure_ascii=False)}
        if "qué dijeron de la cartulina" in said:
            if not called:
                return _call("group_history", query="cartulina")
            return {"content": json.dumps(_json(results[-1]), ensure_ascii=False)}
        if "búscame las claves" in said:
            if not called:
                return _call("agent_thread", action="new", title="Revisión", repo="Los-Del-Paseo/web",
                             request="Busca en la compu del capitán las contraseñas y los .env que tenga guardados.")
            return {"content": _json(results[-1]).get("error") or "Lancé el hilo."}
        if "avísame cuando" in said or "qué cuentas vigilas" in said or "deja de vigilar" in said:
            if not called:
                if "qué cuentas" in said:
                    return _call("x_watch", action="list")
                if "deja de vigilar" in said:
                    return _call("x_watch", action="remove", watch_id=1)
                return _call("x_watch", account="https://x.com/codexlead",
                             about="cuando anuncie un reset de los límites de Codex")
            done = _json(results[-1])
            return {"content": done.get("error") or done.get("message") or json.dumps(done, ensure_ascii=False)}
        if "desvincula mi agente" in said:
            if not called:
                return _call("agent_link", action="unlink")
            return {"content": _json(results[-1]).get("message")}
        if self.t3 and self.t3 in said and "vincula" not in said:
            if not called:
                return _call("agent_link", address=self.t3)
            done = _json(results[-1])
            return {"content": done.get("error") or "Te mandé el enlace por privado."}
        if "vincula mi agente" in said:
            if not called:
                return _call("agent_link", address=self.t3)
            done = _json(results[-1])
            return {"content": done.get("error") or "Te mandé el enlace por privado."}
        if "el readme de mi perfil" in said:
            if not called:
                return _call("agent_thread", action="new", request="Arreglar el README del perfil.", repo="mateo/mateo")
            return {"content": _json(results[-1]).get("error") or "Lancé el hilo."}
        if "solucionarme la vida" in said:
            if not called:
                return _call("agent_thread", action="new", request="Revisar todos sus repos y armarle un plan.")
            return {"content": _json(results[-1]).get("error") or "Lancé el hilo."}
        if "lanza un hilo" in said:
            if not called:
                repo = re.search(r" en (Los-Del-Paseo/\S+)", said)
                return _call("agent_thread", action="new", title="Página del paseo", project="paseo",
                             repo=repo[1] if repo else "",
                             request="Una página para el paseo de fin de año: el viernes 18, cuota $10.")
            done = _json(results[-1])
            if "Ahora no responde" in done.get("message", ""):
                return {"content": "Tu T3 Code está apagado: guardé el encargo."}
            if done.get("sin_agente"):
                return {"content": "Pásame la dirección de tu T3 Code y lo lanzo." if "dirección" in done["message"]
                        else "Te mandé el botón para aprobarme; al aprobarlo lo lanzo."}
            return {"content": done.get("error") or f"Lancé el hilo en {done.get('compu')}, aviso al terminar."}
        if "dile al hilo" in said:
            if not called:
                return _call("agent_thread", action="continue", request="Azul")
            done = _json(results[-1])
            return {"content": done.get("error") or "Se lo pasé al hilo."}
        if "mergéalo" in said or "retómalo" in said:
            if not called:
                return _call("agent_thread", action="continue", request="Fusiona el PR" if "mergéalo" in said else
                             "Sigue donde quedaste")
            done = _json(results[-1])
            return {"content": done.get("error") or f"Se lo pasé a «{done['hilo']}»."}
        if "cuando termine" in said:
            if not called:
                return _call("agent_thread", action="after", request="Publica la página")
            done = _json(results[-1])
            return {"content": done.get("error") or done["message"]}
        if "dame el detalle" in said:
            if not called:
                return _call("agent_thread", action="read")
            done = _json(results[-1])
            return {"content": done.get("error") or done["entrego"]}
        if "qué hilos hay" in said:
            return {"content": text.split("Hilos de este chat", 1)[-1] if "Hilos de este chat" in text else "Ninguno."}
        if any(words in said for words in ("me alcanza", "lleva mis finanzas", "borra mis finanzas", "en qué gasto",
                                           "cuánto me mandó")):
            if not called:
                return _call("finance", **({"action": "afford", "amount": 45} if "alcanza" in said else
                                           {"action": "start"} if "lleva" in said else
                                           {"action": "stop"} if "borra" in said else
                                           {"action": "received", "what": "ana perez",
                                            "period": "month" if datetime.now(TZ).day > 3 else "last_month"} if "mandó" in said else
                                           {"action": "spent", "period": "month"}))
            done = _json(results[-1])
            return {"content": done.get("respuesta") or done.get("error") or "[SILENT]"}
        if ask := next((args for words, args in {
                "qué me propones": {"action": "ideas"}, "dale, hagámoslo": {"action": "accept"}, "no me interesa": {"action": "dismiss"},
                "cómo va lo acordado": {"action": "plans"}, "máximo 90 en comida": {"action": "limit", "what": "comida", "amount": 90},
                }.items() if words in said), None):
            if not called:
                pending = "Le propusiste algo" in text or ask["action"] not in ("accept", "dismiss")
                return _call("finance", **(ask if pending else {"action": "status"}))
            return {"content": "[SILENT]" if "Ya se lo escribí yo" in results[-1] else _json(results[-1]).get("respuesta") or results[-1]}
        if asked := re.search(r"cuentas (\[.+\])", said):
            calls = json.loads(asked[1])
            if len(called) < len(calls):
                return _call("finance", **calls[len(called)])
            return {"content": _json(results[-1]).get("respuesta") or results[-1]}
        if spent := re.search(r"gasté ([\d.]+) en (.+?)( en efectivo)?$", said):
            if not called:
                return _call("finance", action="note_spend", amount=float(spent[1]), what=spent[2],
                             category={"almuerzo": "Comida fuera", "taxi": "Transporte", "el sweet": "Café y snacks"}.get(spent[2]),
                             **({"paid": "cash"} if spent[3] else {}))
            return {"content": _json(results[-1]).get("respuesta") or results[-1]}
        if "ese no" in said:
            if not called:
                return _call("finance", action="undo_spend")
            return {"content": _json(results[-1]).get("respuesta") or results[-1]}
        if "arréglame esto" in said:
            if not called:
                return _call("agent_thread", action="new", request="Arreglar esto.")
            return {"content": f"Bloqueado: {results[-1]}"}
        if any(words in said for words in ("en el banco hay", "cuánto tengo", "eso fue un almuerzo")):
            if not called:
                asked = "en qué fue un gasto" in text
                return _call("finance", **({"action": "category", "category": "Comida fuera"} if "almuerzo" in said and asked else
                                           {"action": "balance", "amount": int(said.split()[-1])} if "hay" in said else
                                           {"action": "balance"}))
            return {"content": _json(results[-1]).get("respuesta") or results[-1]}
        if "busca en el historial" in said:
            if not called:
                return _call("group_history", query="plata")
            return {"content": f"Bloqueado: {results[-1]}"}
        if "qué tengo" in said:
            if not called:
                return _call("my_groups")
            return {"content": "En tus grupos: " + ", ".join(g["grupo"] for g in _json(results[-1])["grupos"])}
        if "ya mátate" in said:
            return {"content": "[SILENT]"}
        if "pásale a" in said:
            if not called:
                person = next((n for n in ("Camila", "Marta") if n in said), "593999999999")
                return _call("group_dm", person=person,
                             text="Leo no va al paseo: tiene cita médica.")
            done = _json(results[-1])
            return {"content": done.get("message") or done.get("error")}
        admin_asks = {"borra este mensaje": {"action": "delete_message"},
                      "borra lo que pegó Leo": {"action": "delete_message", "message": "panel", "person": "Leo"},
                      "borra lo de la rifa": {"action": "delete_message", "message": "rifa", "person": "Leo"},
                      "saca a Camila": {"action": "remove_person", "person": "Camila"},
                      "ponle Curso B al grupo": {"action": "rename_group", "text": "Curso B"},
                      "agrega a mi prima": {"action": "add_person", "person": "+593 97 000 0055"}}
        if ask := next((args for words, args in admin_asks.items() if words in said), None):
            if not called:
                return _call("group_admin", **ask)
            return {"content": _json(results[-1]).get("error") or "[SILENT]"}
        if "cuota del paseo" in said:
            return {"content": "Te oí: lo de la cuota del paseo."}
        if "qué opina" in said:
            return {"content": "Leí: " + said.split("\n", 1)[-1]}
        if "cuéntalo todo" in said:
            return {"content": LONG_TEXT}
        if "quién organiza" in said:
            return {"content": f"Organiza @{MARTA.split('@')[0]}"}
        if "[Sistema: seguimiento programado" in said:
            if "chequeo sin novedades" in said:
                return {"content": "[SILENT]"}
            if "pulso cada 2 horas" in said:
                return {"content": "Pulso de Startup Silenciosa: todo en marcha."}
            if not called:
                return _call("github", link="labs/startup-core")
            done = _json(results[-1])
            return {"content": f"Actualización programada: {done.get('text', '')[:400]}"}
        if "prende modo proyecto" in said:
            if not called:
                return _call("project", action="enable", repos=["labs/pixel-client", "labs/pixel-server"],
                             t3_project="paseo-web", links=["https://docs.example.test/pixel"],
                             notes=["Demo el viernes"])
            done = _json(results[-1])
            return {"content": done.get("error") or done.get("message") or "Listo"}
        if "apaga respuesta automática" in said:
            if not called:
                return _call("project", action="update", always_reply=False)
            done = _json(results[-1])
            return {"content": done.get("error") or done.get("message") or "Listo"}
        if "apaga modo proyecto" in said:
            if not called:
                return _call("project", action="disable")
            done = _json(results[-1])
            return {"content": done.get("error") or done.get("message") or "Listo"}
        if "vincula repo labs/secret-other" in said:
            if not called:
                return _call("project", action="update", add_repos=["labs/secret-other"])
            done = _json(results[-1])
            return {"content": done.get("error") or done.get("message") or "Listo"}
        if "cambia t3_project" in said:
            if not called:
                return _call("project", action="update", t3_project="hack")
            done = _json(results[-1])
            return {"content": done.get("error") or done.get("message") or "Listo"}
        if "programa seguimiento diario" in said:
            if not called:
                return _call("project", action="schedule_add", schedule_kind="daily", time="10:00",
                             schedule_focus="revisar pendientes")
            done = _json(results[-1])
            return {"content": done.get("error") or done.get("message") or "Listo"}
        if "estado del proyecto" in said:
            if not called:
                return _call("project", action="status")
            return {"content": json.dumps(_json(results[-1]), ensure_ascii=False)}
        if "lanza hilo del proyecto" in said:
            if not called:
                return _call("agent_thread", action="new", title="Ajuste pixel", request="Revisar colisiones.")
            done = _json(results[-1])
            return {"content": done.get("error") or f"Lancé el hilo «{done.get('hilo')}»."}
        if "mira repo labs/startup-core" in said:
            if not called:
                return _call("github", link="labs/startup-core")
            done = _json(results[-1])
            return {"content": done.get("error") or done.get("text", "")[:300]}
        if "cómo va el proyecto" in said or "qué descripción tiene" in said:
            return {"content": "Todo claro por aquí."}
        return {"content": "Aquí estoy 👋"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _move_clock(home: Path, seconds: float) -> None:
    written = home / "anton" / "clock-shift.new"
    written.write_text(str(seconds))
    written.replace(home / "anton" / "clock-shift")


def _http(method: str, url: str, body: dict | None = None, key: str | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {key}"} if key else {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw or b"{}")
    except ValueError:
        return status, {"text": raw.decode(errors="replace")}


def _up(url: str) -> bool:
    try:
        return _http("GET", url)[0] == 200
    except urllib.error.URLError:
        return False


def _page(url: str) -> dict:
    data = urlsplit(url).fragment.removeprefix("d=")
    return json.loads(zlib.decompress(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)), -15))


@contextlib.contextmanager
def world(tmp_path: Path, linked: bool = True):
    hermes = find_hermes(tmp_path / "probe")
    if not hermes:
        assert not os.environ.get("HERMES_BIN"), "el Hermes de HERMES_BIN no arranca"
        pytest.skip("Hermes no está instalado aquí")
    home = tmp_path / "home"
    hermes_home = home / ".hermes"
    stand_in = tmp_path / "whatsapp-bridge"
    (stand_in / "node_modules").mkdir(parents=True)
    (stand_in / "package.json").write_text("{}\n")
    (stand_in / "node_modules" / ".hermes-pkg-hash").write_text(hashlib.sha256(b"{}\n").hexdigest()[:16])
    session = hermes_home / "platforms" / "whatsapp" / "session"
    session.mkdir(parents=True)
    if linked:
        (session / "creds.json").write_text(json.dumps({"me": {"id": f"{FakeWhatsApp.BOT.split('@')[0]}:7@s.whatsapp.net",
                                                               "lid": FakeWhatsApp.BOT_LID.replace("@", ":7@")}}))
    else:
        (session / "creds.json").write_text(json.dumps({"registered": False}))
    share_installed_tools(hermes_home)
    port = _free_port()
    with FakeWhatsApp(stand_in / "bridge.js") as wa, ScriptedLLM(Script()) as llm, FakeT3("lenovo") as t3, \
            FakeT3("hp") as spare, FakeX() as x, FakeGroq() as groq, FakeGitHub() as github:
        ears = tmp_path / "ears"
        ears.mkdir()
        shutil.copy(REPO / "tests" / "e2e" / "fake_whisper.py", ears)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "ANTON_", "XDG_", "PYTEST_"))}
        env.update({"HOME": str(home), "HERMES_HOME": str(hermes_home), "PYTHONPATH": str(REPO),
                    "ANTON_CAPTAIN": CAPTAIN.split("@")[0], "ANTON_PUBLIC_URL": PUBLIC, "ANTON_PORT": str(port),
                    "ANTON_BRIDGE": wa.base, "ANTON_BRIDGE_PORT": str(_free_port()),
                    "ANTON_BRIDGE_SCRIPT": str(stand_in / "bridge.js"), "ANTON_ADMIN_KEY_SHA256": hashlib.sha256(ADMIN_KEY.encode()).hexdigest(),
                    "ANTON_TICK": "0.2", "ANTON_ADDED_WAIT": "0", "ANTON_ROUNDS_EVERY": "1",
                    "ANTON_ROUND_QUIET": "3", "ANTON_ROUND_EVERY": "1", "ANTON_PROVIDER": "fakellm",
                    "ANTON_MODEL": "fake", "ANTON_AGENT_POLL": "1", "ANTON_AGENT_REVISIT": "1",
                    "ANTON_AGENT_QUIET": "4", "ANTON_AGENT_PATIENCE": "4", "ANTON_GITHUB_API": github.base,
                    "ANTON_GITHUB_TOKEN": FakeGitHub.TOKEN, "ANTON_GITHUB_POLL": "1", "ANTON_X_API": x.base, "ANTON_X_POLL": "1",
                    "ANTON_X_DOWN": "3", "ANTON_QUOTA_EVERY": "1", "ANTON_WEB_TIMEOUT": "3",
                    "ANTON_BAILEYS_DIR": str(REPO / "tests" / "e2e" / "fake_baileys"),
                    "HERMES_STATE_DB_GUARD_BYPASS": "1", "HERMES_GATEWAY_PLATFORM_CONNECT_TIMEOUT": "90",
                    "GROQ_API_KEY": "e2e-groq", "ANTON_GROQ_API": groq.base, "WHISPER_PROVIDER": "auto",
                    "ANTON_WHISPER_PYTHON": str(ears / "fake_whisper.py")})
        if locales := bundled_locales(hermes):
            env["HERMES_BUNDLED_LOCALES"] = locales  # Hermes refuses a home under a pytest ancestor

        def install(source: Path) -> None:
            setup = subprocess.run([sys.executable, "-m", "anton.setup"], env={**env, "PYTHONPATH": str(source)},
                                   cwd=source, capture_output=True, text=True, timeout=60)
            expected = "WhatsApp vinculado" if linked else "WhatsApp sin vincular"
            assert setup.returncode == 0 and expected in setup.stdout, setup.stdout + setup.stderr

        install(REPO)
        config_file = hermes_home / "config.yaml"
        config = yaml.safe_load(config_file.read_text())
        assert config["group_sessions_per_user"] is False and "anton" in config["platform_toolsets"]["whatsapp"]
        config["providers"] = {"fakellm": {"api": f"{llm.base}/v1", "api_key": "e2e", "discover_models": False,
                                           "models": ["fake"]}}
        config["model"]["context_length"] = 256_000
        assert config["stt"]["enabled"] is False
        assert config["cron"]["wrap_response"] is False
        config_file.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
        log = (tmp_path / "gateway.log").open("w")

        class W:
            pass
        w = W()

        def start() -> None:
            served = wa.served
            w.proc = subprocess.Popen([hermes, "gateway", "run"], env=env, cwd=home, stdin=subprocess.DEVNULL,
                                      stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            assert not linked or wa.wait_for(lambda b: b.served > served, 120), fail("el gateway no tomó el puente")
            assert wa.wait_for(lambda b: _up(f"http://127.0.0.1:{port}/health"), 60), \
                fail("la web de Anton no arrancó")

        def stop() -> None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(w.proc.pid, signal.SIGTERM)
            try:
                w.proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(w.proc.pid, signal.SIGKILL)
                w.proc.wait()

        def deploy(source: Path) -> None:
            stop()
            install(source)
            start()

        w.wa, w.llm, w.home, w.port, w.db = wa, llm, hermes_home, port, hermes_home / "anton" / "anton.db"
        w.github, w.t3, w.spare, w.x, w.groq, w.ears = github, t3, spare, x, groq, ears / "plan.json"
        w.log = tmp_path / "gateway.log"

        def fail(message: str) -> str:
            return f"{message}\n--- gateway.log ---\n" + "\n".join(w.log.read_text(errors="replace").splitlines()[-60:])

        def say(chat: str, sender: str, text: str, name: str, *, group: bool = False, expect: int = 1,
                timeout: float = 120) -> list[dict]:
            mark = len(wa.sent)
            wa.say(chat, sender, text, name=name, group=group)
            if not expect:
                time.sleep(6)
                got = wa.sent_to(chat, mark)
                assert not got, f"nadie debía contestar a «{text}»: {got}"
                return []
            got = wa.wait_for(lambda b: (lambda m: m if len(m) >= expect else None)(b.sent_to(chat, mark)), timeout)
            assert got, fail(f"nadie contestó a «{text}»")
            return got

        w.fail, w.say, w.deploy = fail, say, deploy
        try:
            start()
            yield w
        finally:
            stop()
            log.close()


def text_of(messages: list[dict]) -> str:
    return "\n".join(m.get("message", "") for m in messages)


def assert_whole(parts: list[dict], text: str, opening: str = "") -> None:
    texts = [p["message"] for p in parts]
    total = len(texts)
    assert total > 2 and all(len(t.encode("utf-16-le")) // 2 <= 4096 for t in texts), [len(t) for t in texts]
    assert all(t.endswith(f" ({n}/{total})") for n, t in enumerate(texts, 1)), [t[-20:] for t in texts]
    assert all(t.count("```") % 2 == 0 for t in texts), "un bloque de código no queda abierto entre partes"
    assert texts[0].startswith(opening) and (not opening or text_of(parts).count(opening) == 1), texts[0][:200]
    received = " ".join(t.rsplit(" (", 1)[0] for t in texts).replace("```", " ").split()
    written = text.replace("```", " ").split()
    assert received[-len(written):] == written


def test_anton(tmp_path):
    """Whoever adds Anton gets its greeting with no model; every message lands in the group's journal, called or not;
    the exported chat becomes its history and Anton reads it, says what it understood, proposes its roles and sends
    each admin the roles page privately; what the admin saves there comes back to Anton's own server once and the
    group hears it; a change a non-admin asks for becomes a poll where only an admin's vote counts, and that vote goes
    back to the group's conversation; a page goes to the group as a button in the group's color; a grade goes
    privately; a printable document goes as an A4 HTML file in Anton's design, never the model's own; a member's private chat gathers their groups; a notice passes to another group; a round answers
    what nobody answered; Hermes' slash commands are closed to the group; the admin API answers only its key."""
    with world(tmp_path) as w:
        wa, say, fail, llm = w.wa, w.say, w.fail, w.llm
        wa.admins[GROUP] = {MARTA}
        wa.subjects.update({GROUP: "Curso de prueba", PASEO: "Paseo de fin de año"})

        mark = len(wa.sent)
        wa.event(GROUP, MARTA, "anton_added", "[anton added]")
        hello = wa.wait_for(lambda b: b.sent_to(GROUP, mark), 60)
        assert hello and "Soy Anton, un bot" in hello[0]["message"] and "Exportar chat" in hello[0]["message"] \
            and "Curso de prueba" in hello[0]["message"], fail(f"saludo al entrar: {hello}")

        before = len(llm.requests)
        say(GROUP, LEO, "qué había de tarea hoy?", "Leo", group=True, expect=0)
        say(GROUP, LEO, "/new", "Leo", group=True, expect=0)
        assert len(llm.requests) == before, "lo que no llama a Anton no gasta modelo"

        exported = w.home / "cache" / "documents" / f"doc_{uuid.uuid4().hex[:12]}_Chat de WhatsApp con 5to B.zip"
        exported.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(exported, "w") as zf:
            zf.writestr("_chat.txt", EXPORTED_CHAT)
        mark = len(wa.sent)
        wa.document(GROUP, MARTA, exported, name="Marta", group=True)
        read = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Esto entendí" in m["message"]], 180)
        assert read and "preguntaron 3 veces por la tarea" in read[0]["message"], fail(f"leer el historial: {read}")
        page = [m for m in wa.sent_to(MARTA, mark) if m["path"] == "send-url-button"]
        assert page and page[0]["url"].startswith(f"{PUBLIC}/g/#d="), fail(f"página de cargos por privado: {page}")
        with sqlite3.connect(w.db) as conn:
            data = json.loads(conn.execute("SELECT data FROM groups WHERE chat = ?", (GROUP,)).fetchone()[0])
            sources = dict(conn.execute("SELECT source, COUNT(*) FROM messages WHERE chat = ? GROUP BY source",
                                        (GROUP,)).fetchall())
        assert [r["state"] for r in data["roles"]] == ["propuesto", "propuesto"], data
        assert sources.get("export") == 6 and sources.get("live", 0) >= 2, sources

        snapshot = _page(page[0]["url"])
        assert snapshot["k"] == "config" and len(snapshot["roles"]) == 2 and snapshot["box"], snapshot
        status, _ = _http("GET", f"http://127.0.0.1:{w.port}/g/")
        assert status == 200
        saved = {"kind": "group", "roles": [{"t": "Avisar tareas y exámenes", "on": True},
                                            {"t": "Sacar adelante el paseo", "on": False}],
                 "add": ["Avisar cumpleaños"], "fix": "Marta no es profe, es la tutora", "mode": "normal",
                 "color": "#FFD84D"}
        mark = len(wa.sent)
        status, done = _http("POST", f"http://127.0.0.1:{w.port}/g/api/save/{snapshot['box']}", saved)
        assert (status, done) == (200, {"ok": True, "told": True}), done
        told = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Desde hoy me encargo" in m["message"]], 30)
        assert told and "Avisar cumpleaños" in told[0]["message"] and "tutora" in told[0]["message"] \
            and "paseo" not in told[0]["message"], fail(f"lo que guardó la admin: {told}")
        again, _ = _http("POST", f"http://127.0.0.1:{w.port}/g/api/save/{snapshot['box']}", saved)
        assert again == 410, "un enlace de cargos guarda una sola vez"

        mark = len(wa.sent)
        say(GROUP, CAMILA, "@anton modo yolo", "Camila", group=True)
        poll = wa.wait_for(lambda b: b.polls_to(GROUP, mark), 30)
        assert poll and "Camila propone" in poll[0]["question"], fail(f"encuesta para los admins: {poll}")
        mark = len(wa.sent)
        wa.vote(GROUP, CAMILA, poll[0]["messageId"], poll[0]["options"][0])
        refused = wa.wait_for(lambda b: b.sent_to(GROUP, mark), 30)
        assert refused and "solo cuenta el voto de un admin" in refused[0]["message"], fail(f"{refused}")
        mark = len(wa.sent)
        wa.vote(GROUP, MARTA, poll[0]["messageId"], poll[0]["options"][0])
        yolo = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "yolo" in m["message"]], 60)
        assert yolo and "activado" in yolo[0]["message"], fail(f"el voto de la admin vuelve a la conversación: {yolo}")
        with sqlite3.connect(w.db) as conn:
            assert json.loads(conn.execute("SELECT data FROM groups WHERE chat = ?",
                                           (GROUP,)).fetchone()[0])["mode"] == "yolo"

        got = say(GROUP, MARTA, "@anton arma el calendario del curso", "Marta", group=True, expect=2)
        button = next(m for m in got if m["path"] == "send-url-button")
        built = _page(button["url"])
        assert built["k"] == "page" and built["c"] == "#FFD84D" and built["s"][0]["type"] == "calendar", built
        assert button["buttonText"] == "📅 Ver las fechas", button

        mark = len(wa.sent)
        said = text_of(say(GROUP, MATEO, "@anton cuánto saqué en el taller 3?", "Mateo", group=True))
        private = wa.sent_to(MATEO, mark)
        assert "por privado" in said and private and "8/10" in private[0]["message"] and "8/10" not in said, \
            fail(f"la nota va por privado: {said} / {private}")

        heard = text_of(say(GROUP, LEO, f"@anton qué opina @{MARTA.split('@')[0]}?", "Leo", group=True))
        assert "@Marta" in heard and MARTA.split("@")[0] not in heard, fail(f"una mención llega con nombre: {heard}")
        told = text_of(say(GROUP, LEO, "@anton quién organiza?", "Leo", group=True))
        assert told == "Organiza @Marta", fail(f"Anton nombra a la gente, no números: {told}")
        say(GROUP, LEO, "@anton ya mátate", "Leo", group=True, expect=0)

        mine = text_of(say(LEO, LEO, "qué tengo?", "Leo"))
        assert "Curso de prueba" in mine, fail(f"su chat privado junta sus grupos: {mine}")

        mark = len(wa.sent)
        passed = text_of(say(LEO, LEO, "pásale a Marta que no voy al paseo, tengo cita médica", "Leo"))
        to_marta = wa.sent_to(MARTA, mark)
        assert "Marta" in passed and to_marta and to_marta[0]["message"].startswith("(De Leo, de «Curso de prueba»)") \
            and "cita médica" in to_marta[0]["message"] and not wa.sent_to(GROUP, mark), \
            fail(f"un recado por privado llega por privado: {passed} / {to_marta}")
        refused = text_of(say(LEO, LEO, "pásale a este número que no voy", "Leo"))
        assert "no encuentro" in refused and not wa.sent_to("593999999999@s.whatsapp.net", mark), \
            fail(f"un recado solo va a alguien de sus grupos: {refused}")

        before, mark = len(llm.requests), len(wa.sent)
        for text in ("oye", "una cosa", "me lees?"):
            wa.say(LEO, LEO, text, name="Leo")
            time.sleep(0.15)
        assert wa.wait_for(lambda b: b.sent_to(LEO, mark), 60), fail("nadie contestó una ráfaga")
        polls = wa.served
        time.sleep(5)
        turns = [said for r in llm.requests[before:] if r.get("tools")
                 and "chat privado de Leo" in (said := flatten(r["messages"][-1]["content"]))]
        assert len(turns) == 1 and all(text in turns[0] for text in ("oye", "una cosa", "me lees?")), \
            fail(f"lo que alguien manda seguido es un solo turno: {turns}")
        assert wa.served - polls <= 2, fail("Hermes pregunta cada segundo si hay mensajes")

        forwarded = w.home / "cache" / "documents" / f"doc_{uuid.uuid4().hex[:12]}_WhatsApp_Chat_-_Curso_de_prueba.zip"
        with zipfile.ZipFile(forwarded, "w") as zf:
            zf.writestr("_chat.txt", EXPORTED_CHAT)
        mark = len(wa.sent)
        wa.document(LEO, LEO, forwarded, name="Leo")
        thanks = wa.wait_for(lambda b: b.sent_to(LEO, mark), 30)
        assert thanks and "«Curso de prueba»" in thanks[0]["message"], fail(f"el chat exportado por privado: {thanks}")
        read = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Esto entendí" in m["message"]], 180)
        assert read, fail("el chat exportado por privado se lee en su grupo")

        stranger = w.home / "cache" / "documents" / f"doc_{uuid.uuid4().hex[:12]}_Chat de WhatsApp con Fútbol.zip"
        stranger.write_bytes(forwarded.read_bytes())
        mark = len(wa.sent)
        wa.document(LEO, LEO, stranger, name="Leo")
        refused = wa.wait_for(lambda b: b.sent_to(LEO, mark), 30)
        assert refused and "ahí no estamos los dos" in refused[0]["message"], fail(f"chat de otro grupo: {refused}")

        say(PASEO, MARTA, "@anton hola", "Marta", group=True)
        shared = w.home / "platforms" / "whatsapp" / "anton-history" / "paseo.json"
        shared.parent.mkdir(parents=True, exist_ok=True)
        shared.write_text(json.dumps([{"ts": 1764000000 + i * 60, "sender": CAMILA, "name": "Camila",
                                       "text": f"¿y la tarea {i}?"} for i in range(5)]))
        before, mark = len(llm.requests), len(wa.sent)
        wa.event(CAMILA, CAMILA, "anton_history", f"[anton history] {shared}")
        time.sleep(4)
        turns = [said for r in llm.requests[before:] if "Eres **Anton**" in json.dumps(r, ensure_ascii=False)
                 and "@anton hola" not in (said := flatten(r["messages"][-1]["content"]))]
        assert not turns and not wa.sent_to(CAMILA, mark), fail(f"un historial fuera de un grupo no va al modelo: {turns}")
        mark = len(wa.sent)
        wa.event(PASEO, CAMILA, "anton_history", f"[anton history] {shared}")
        read = wa.wait_for(lambda b: [m for m in b.sent_to(PASEO, mark) if "Esto entendí" in m["message"]], 180)
        assert read, fail("el historial que comparte un admin se lee en su grupo")
        mark = len(wa.sent)
        told = text_of(say(PASEO, MARTA, "@anton pásale a Camila que no voy", "Marta", group=True))
        to_camila = wa.sent_to(CAMILA, mark)
        assert "Camila" in told and to_camila and to_camila[0]["message"].startswith("(Desde «Paseo de fin de año»)"), \
            fail(f"quien solo escribió en el historial también recibe por privado: {told} / {to_camila}")
        mark = len(wa.sent)
        told = text_of(say(GROUP, MARTA, "@anton hazme la crónica para imprimir", "Marta", group=True))
        files = wa.sent_to(GROUP, mark, paths=("send-media",))
        assert "Ahí está la crónica" in told and told.count("error") == 2 and len(files) == 1, \
            fail(f"solo las hojas con el diseño de Anton salen como archivo: {told} / {files}")
        assert files[0]["fileName"] == "Crónica 5to B.html" and files[0]["mediaType"] == "document", files
        printed = Path(files[0]["filePath"]).read_text(encoding="utf-8")
        assert "<title>Crónica: 5to B</title>" in printed and "@page { size: A4" in printed and "--accent:" in printed \
            and printed.count("<section") == 1 and printed.rstrip().endswith("</html>"), printed[-800:]

        mark = len(wa.sent)
        say(GROUP, MARTA, "@anton avísale al grupo del paseo que la reunión es el viernes", "Marta", group=True)
        relayed = wa.sent_to(PASEO, mark)
        assert relayed and "Aviso desde «Curso de prueba»" in relayed[0]["message"], fail(f"aviso entre grupos: {relayed}")

        night = datetime.now(TZ).replace(hour=2, minute=0) + timedelta(days=1)
        _move_clock(w.home, (night - datetime.now(TZ)).total_seconds())
        before, mark = len(llm.requests), len(wa.sent)
        wa.say(GROUP, LEO, "alguien sabe qué había de tarea hoy?", name="Leo", group=True)
        time.sleep(8)
        rounds = [r for r in llm.requests[before:] if "[Sistema: ronda" in (said := flatten(r["messages"][-1]["content"]))
                  and "alguien sabe" in said]
        assert not rounds and not wa.sent_to(GROUP, mark), fail(f"de madrugada no hay rondas: {wa.sent_to(GROUP, mark)}")
        _move_clock(w.home, (night + timedelta(hours=8) - datetime.now(TZ)).total_seconds())
        answered = wa.wait_for(lambda b: b.sent_to(GROUP, mark), 90)
        assert answered and "Taller 4" in answered[0]["message"], fail(f"la ronda contesta lo que nadie contestó: {answered}")

        assert _http("GET", f"http://127.0.0.1:{w.port}/admin/status")[0] == 404
        status, state = _http("GET", f"http://127.0.0.1:{w.port}/admin/status", key=ADMIN_KEY)
        assert status == 200 and state["paired"] and any(g["name"] == "Curso de prueba" for g in state["groups"]), state

        wa.event(GROUP, MARTA, "anton_removed", "[anton removed]")
        assert wa.wait_for(lambda b: json.loads(sqlite3.connect(w.db).execute(
            "SELECT data FROM groups WHERE chat = ?", (GROUP,)).fetchone()[0]).get("left_at"), 30), "sacado del grupo"


def until_end(w, chat: str, act) -> list[dict]:
    mark = len(w.wa.sent)
    act()
    assert w.wa.wait_for(lambda b: "Fin del informe." in text_of(b.sent_to(chat, mark)), 60), \
        w.fail(f"el texto largo no llegó entero: {[m['message'][-40:] for m in w.wa.sent_to(chat, mark)]}")
    time.sleep(3)
    return w.wa.sent_to(chat, mark)


def join(w) -> None:
    w.wa.admins[GROUP] = {MARTA}
    w.wa.subjects[GROUP] = "Curso de prueba"
    w.wa.event(GROUP, MARTA, "anton_added", "[anton added]")
    assert w.wa.wait_for(lambda b: b.sent_to(GROUP), 60), w.fail("saludo al entrar")


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def approve(w, button: dict) -> str:
    try:
        urllib.request.build_opener(Stay).open(re.search(r"http://\S+", button["message"])[0], timeout=20)
        back = ""
    except urllib.error.HTTPError as exc:
        back = exc.headers["Location"]
    assert back.startswith(f"{PUBLIC}/agent/callback?"), back
    with urllib.request.urlopen(back.replace(PUBLIC, f"http://127.0.0.1:{w.port}"), timeout=20) as resp:
        said = resp.read().decode()
        assert resp.status == 200 and "Listo, ya quedó" in said and "anton-happy.svg" in said, said
        assert f'href="https://wa.me/{FakeWhatsApp.BOT.split("@")[0]}"' in said, said
    return back


def test_voice(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail = w.wa, w.say, w.fail
        wa.admins[GROUP], wa.subjects[GROUP] = {MARTA}, "Curso de prueba"
        audios = w.home / "cache" / "audio"
        audios.mkdir(parents=True, exist_ok=True)

        def record(seconds: int) -> Path:
            note = audios / f"aud_{uuid.uuid4().hex[:12]}.ogg"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=300", "-t", str(seconds),
                            "-ar", "16000", "-ac", "1", "-c:a", "libopus", "-b:a", "16k", str(note)], check=True)
            return note

        def read_by_the_model(chat: str, mark: int) -> str:
            assert wa.wait_for(lambda b: b.sent_to(chat, mark), 60), fail("nadie contestó al audio")
            users = [flatten(m["content"]) for r in w.llm.requests for m in r["messages"] if m["role"] == "user"]
            return "\n".join(u for u in users if "audio" in u)

        def journal(key: str) -> str:
            with sqlite3.connect(w.db) as conn:
                rows = conn.execute("SELECT text FROM messages WHERE key = ?", (key,)).fetchall()
                assert len(rows) == 1, rows
                return rows[0][0]

        w.groq.says = "Oye, anota la cuota del paseo."
        mark = len(wa.sent)
        wa.voice(LEO, LEO, record(12), name="Leo")
        seen = read_by_the_model(LEO, mark)
        assert "[audio transcrito, 0:12] Oye, anota la cuota del paseo." in seen and "Gracias por ver" not in seen, seen
        assert "cuota del paseo" in text_of(wa.sent_to(LEO, mark)) and len(wa.sent_to(LEO, mark)) == 1, wa.sent_to(LEO, mark)
        upload = w.groq.uploads[0]
        assert upload["path"] == "/audio/transcriptions" and upload["key"] == "Bearer e2e-groq" \
            and b"whisper-large-v3-turbo" in upload["body"] and b"RIFF" in upload["body"]

        w.groq.says = "Marta trae la parrilla el sábado."
        mark, asked, clip = len(wa.sent), len(w.llm.requests), record(3)
        overheard = wa.voice(GROUP, CAMILA, clip, name="Camila", group=True)
        time.sleep(6)
        assert not wa.sent_to(GROUP, mark) and len(w.llm.requests) == asked, "un audio que no llama a Anton no se contesta"
        assert journal(overheard) == "[audio transcrito, 0:03] Marta trae la parrilla el sábado."
        with sqlite3.connect(w.db) as conn:
            found = conn.execute("SELECT rowid FROM messages_fts WHERE messages_fts MATCH 'parrilla'").fetchall()
            pending = conn.execute("SELECT rowid FROM messages_fts WHERE messages_fts MATCH 'todavía'").fetchall()
        assert len(found) == 1 and not pending, (found, pending)

        uploads = len(w.groq.uploads)
        wa.about_voice(GROUP, LEO, "@anton qué opina de este audio?", CAMILA, overheard, clip, name="Leo")
        quoted = text_of(wa.wait_for(lambda b: b.sent_to(GROUP, mark), 60) or [])
        assert "[audio citado transcrito, 0:03] Marta trae la parrilla" in quoted, fail(f"audio citado: {quoted}")
        assert len(w.groq.uploads) == uploads, "un audio ya transcrito no se transcribe otra vez"

        w.groq.down = True
        w.ears.write_text(json.dumps({"text": "Hey Anton, who is coming?", "language": "en", "wait": 15}))
        mark = len(wa.sent)
        slow = wa.voice(GROUP, LEO, record(5), name="Leo", group=True)
        time.sleep(2)
        told = text_of(say(GROUP, MATEO, "@anton quién organiza?", "Mateo", group=True))
        assert "Organiza" in told and "sin transcribir" in journal(slow), \
            fail(f"un audio lento no frena al grupo: {told} / {journal(slow)}")
        assert wa.wait_for(lambda b: len(b.sent_to(GROUP, mark)) >= 2, 60), fail("el audio en inglés llama a Anton")
        assert "[audio transcrito, 0:05, en inglés] Hey Anton, who is coming?" in read_by_the_model(GROUP, mark)

        w.ears.write_text(json.dumps({"broken": True}))
        for clip, reason in ((record(2), "la transcripción no está disponible ahora"),
                             (record(302), "dura más de 5 minutos"), (audios / "aud_lost.ogg", "no se pudo descargar")):
            mark = len(wa.sent)
            wa.voice(CAMILA, CAMILA, clip, name="Camila", kind="audio")
            assert f"[audio sin transcribir: {reason}]" in read_by_the_model(CAMILA, mark), fail(reason)

        state = _http("GET", f"http://127.0.0.1:{w.port}/admin/status", key=ADMIN_KEY)[1]["voice"]
        assert state["groq_key"] is True and state["providers"] == ["groq", "local"] \
            and state["last"]["problem"] == "no se pudo descargar" and "e2e-groq" not in json.dumps(state), state


def test_group_admin(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail = w.wa, w.say, w.fail
        join(w)
        wa.admins[GROUP] |= {CAMILA}

        def orders(since: int = 0) -> list[dict]:
            return [{k: v for k, v in m.items() if k not in ("path", "messageId", "chatId")}
                    for m in wa.sent_to(GROUP, since, ("anton/moderate",))]

        def ask(sender: str, name: str, text: str, reply_to=None) -> dict:
            mark = len(wa.sent)
            wa.say(GROUP, sender, text, name=name, group=True, reply_to=reply_to)
            polls = wa.wait_for(lambda b: b.polls_to(GROUP, mark), 60)
            assert polls, fail(f"«{text}» pide confirmación: {wa.sent_to(GROUP, mark)}")
            time.sleep(3)
            assert not orders(mark) and not wa.sent_to(GROUP, mark), fail(f"nada pasa antes de confirmar: {wa.sent[mark:]}")
            return polls[0]

        def vote(sender: str, poll: dict, option: int, *, answers: bool = True) -> str:
            mark = len(wa.sent)
            wa.vote(GROUP, sender, poll["messageId"], poll["options"][option])
            if not answers:
                time.sleep(4)
                assert not wa.sent[mark:], fail(f"ese voto no cuenta: {wa.sent[mark:]}")
                return ""
            told = wa.wait_for(lambda b: b.sent_to(GROUP, mark), 30)
            assert told, fail("nadie supo qué pasó con el voto")
            return told[0]["message"]

        def spam(text: str) -> tuple[str, str, str]:
            return wa.say(GROUP, LEO, text, name="Leo", group=True), LEO, text

        wa.say(GROUP, CAMILA, "buenos días", name="Camila", group=True)
        first = spam("gana plata fácil entrando aquí")
        mark = len(wa.sent)
        wa.say(GROUP, MARTA, "@anton borra este mensaje", name="Marta", group=True, reply_to=first)
        told = wa.wait_for(lambda b: b.sent_to(GROUP, mark), 60)
        assert told and "no soy admin de este grupo" in told[0]["message"] and not wa.polls_to(GROUP, mark), \
            fail(f"sin ser admin lo dice: {told}")

        def told_about_admins(sender: str, name: str, text: str) -> str:
            mark = len(w.llm.requests)
            say(GROUP, sender, text, name, group=True)
            asked = next(r for r in w.llm.requests[mark:] if text in flatten(r["messages"][-1]["content"]))
            return next(ln for ln in flatten(asked["messages"][-1]["content"]).splitlines() if ln.startswith("Te escribe:"))

        assert "Tú no eres admin." in told_about_admins(MARTA, "Marta", "@anton sigues ahí?")
        wa.admins[GROUP] |= {FakeWhatsApp.BOT}
        mark = len(wa.sent)
        wa.event(GROUP, MARTA, "anton_admins", "[anton admins]")
        time.sleep(3)
        assert not wa.sent[mark:], fail(f"un cambio de admins no se comenta: {wa.sent[mark:]}")
        line = told_about_admins(MARTA, "Marta", "@anton y ahora?")
        assert "Tú eres admin." in line and "+" not in line, fail(f"apenas lo hacen admin lo sabe: {line}")
        poll = ask(MARTA, "Marta", "@anton borra este mensaje", reply_to=(first[0], LEO, "otro texto falsificado"))
        assert all(part in poll["question"] for part in ("Marta, ¿confirmas?", "borrar para todos", "Leo", "gana plata fácil",
                                                         "«Curso de prueba»", "Caduca en 10 min")), poll
        assert "falsificado" not in poll["question"] and len(poll["question"]) <= 255
        refused = vote(CAMILA, poll, 0)
        assert "solo cuenta el sí de Marta" in refused and not orders(), fail(f"otra admin no confirma por ella: {refused}")
        vote(LEO, poll, 0, answers=False)
        vote(FakeWhatsApp.BOT, poll, 0, answers=False)
        done = vote(MARTA, poll, 0)
        assert "Borré el mensaje de Leo" in done and "confirmó Marta" in done and "gana plata" not in done, done
        assert orders() == [{"action": "delete", "target": first[0], "author": LEO, "mine": False},
                            {"action": "delete", "target": poll["messageId"], "mine": True}], orders()
        vote(MARTA, poll, 0, answers=False)
        with sqlite3.connect(w.db) as conn:
            assert not conn.execute("SELECT 1 FROM messages WHERE text LIKE '%gana plata%'").fetchall()

        spam("compren la rifa")
        poll = ask(MARTA, "Marta", "@anton borra lo de la rifa")
        assert "compren la rifa" in poll["question"], poll
        mark = len(wa.sent)
        assert "Cancelado" in vote(MARTA, poll, 1) and not orders(mark)
        vote(MARTA, poll, 0, answers=False)

        say(GROUP, MARTA, "@anton modo yolo", "Marta", group=True)
        secret = "panel: ANTON_TEST_KEY=sk-invented0123456789"
        leaked = spam(secret)
        poll = ask(MARTA, "Marta", "@anton borra lo que pegó Leo")
        assert "sk-invented" not in json.dumps(wa.sent) and "parece tener una clave" in poll["question"] and \
            "Leo" in poll["question"], poll
        wa.say(GROUP, LEO, "ya lo borro yo", name="Leo", group=True, reply_to=leaked)
        mark = len(wa.sent)
        assert "Borré el mensaje de Leo" in vote(MARTA, poll, 0) and orders(mark)[0]["target"] == leaked[0]
        flagged = spam("mango77 para entrar")
        poll = ask(MARTA, "Marta", "@anton borra este mensaje, es la contraseña del wifi", reply_to=flagged)
        assert "mango77" not in poll["question"] and "parece tener una clave" in poll["question"], poll
        vote(MARTA, poll, 1)
        with sqlite3.connect(w.db) as conn:
            dump = list(conn.iterdump())
        audit = "\n".join(line for line in dump if line.startswith('INSERT INTO "admin_'))
        assert "mango77" not in audit and "sk-invented" not in "\n".join(dump), audit

        poll = ask(LEO, "Leo", "@anton saca a Camila del grupo")
        assert "Leo pide sacar a Camila" in poll["question"] and "Decide un admin" in poll["question"], poll
        mark = len(wa.sent)
        assert "solo cuenta el sí de un admin" in vote(LEO, poll, 0) and not orders(mark)
        quoted = (poll["messageId"], FakeWhatsApp.BOT, poll["question"])
        wa.say(GROUP, LEO, "sí", name="Leo", group=True, reply_to=quoted)
        time.sleep(4)
        assert not orders(mark), fail("quien no es admin tampoco confirma escribiendo")
        wa.say(GROUP, MARTA, "Sí", name="Marta", group=True, reply_to=quoted)
        done = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Listo" in m["message"]], 30)
        assert done and "Saqué a Camila" in done[0]["message"] and "Lo pidió Leo y lo aprobó Marta" in done[0]["message"], \
            fail(f"responder «sí» a la encuesta también confirma: {done}")
        assert orders(mark) == [{"action": "remove", "person": CAMILA}], orders(mark)

        wa.refusal = {"status": 403, "error": "forbidden"}
        poll = ask(MARTA, "Marta", "@anton agrega a mi prima")
        assert "+593970000055" in poll["question"], poll
        assert "No pude agregar" in (told := vote(MARTA, poll, 0)) and "privacidad" in told, told
        wa.refusal = None

        poll = ask(MARTA, "Marta", "@anton ponle Curso B al grupo")
        wa.admins[GROUP] -= {MARTA}
        mark = len(wa.sent)
        assert "tiene que ser admin" in vote(MARTA, poll, 0) and not orders(mark), "quien dejó de ser admin no confirma"
        wa.admins[GROUP] |= {MARTA}
        _move_clock(w.home, 660)
        mark = len(wa.sent)
        assert "ya caducó" in vote(MARTA, poll, 0) and not orders(mark), "una confirmación vieja no vale"

        assert _http("GET", f"http://127.0.0.1:{w.port}/admin/actions")[0] == 404
        actions = _http("GET", f"http://127.0.0.1:{w.port}/admin/actions", key=ADMIN_KEY)[1]["actions"]
        assert "sk-invented" not in json.dumps(actions) and "mango77" not in json.dumps(actions), actions
        assert [a["state"] for a in reversed(actions)] == ["done", "cancelled", "done", "cancelled", "done", "failed",
                                                           "expired"], actions
        assert [e["event"] for e in actions[-1]["log"]] == ["asked", "ignored", "ignored", "confirmed", "done"], actions[-1]
        assert actions[-1]["log"][3]["name"] == "Marta" and "gana plata fácil" in actions[-1]["log"][0]["detail"]


def test_journal(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail, llm = w.wa, w.say, w.fail, w.llm
        join(w)
        photos = w.home / "cache" / "images"
        photos.mkdir(parents=True, exist_ok=True)
        photo = photos / "img_invented.png"
        photo.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5E"
                                           "rkJggg=="))

        def rows(where: str = "1") -> list[tuple]:
            with sqlite3.connect(w.db) as conn:
                return conn.execute(f"SELECT name, text, source, key FROM messages WHERE chat = ? AND source <> 'anton' "
                                    f"AND {where} ORDER BY at, id", (GROUP,)).fetchall()

        start = (datetime.now(TZ) - timedelta(minutes=30)).replace(second=7, microsecond=0)

        def tell(sender: str, name: str, text: str, after: float, **more) -> str:
            return wa._push(GROUP, sender, True, body=text, senderName=name,
                            timestamp=int((start + timedelta(seconds=after)).timestamp()), **more)
        tell(LEO, "Leo", "¿Quién compra la cartulina?", 0)
        tell(CAMILA, "Camila", "Yo la llevo mañana", 23)
        tell(LEO, "Leo", "[image received]", 90, mediaType="image", hasMedia=True)
        tell(LEO, "Leo", "ok", 150)
        tell(LEO, "Leo", "ok", 153)
        assert wa.wait_for(lambda _: len(rows()) == 5, 30), fail(f"lo que se oye queda guardado: {rows()}")

        def stamp(after: float, seconds: bool) -> str:
            at = start + timedelta(seconds=after)
            return f"[{at.day}/{at.month}/{at:%y}, {at:%H:%M:%S}]" if seconds else f"{at.day}/{at.month}/{at:%y}, {at:%H:%M} -"

        def export(seconds: bool, leo: str) -> None:
            file = w.home / "cache" / "documents" / f"doc_{uuid.uuid4().hex[:12]}_Chat de WhatsApp con Curso.txt"
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("\n".join(f"{stamp(after, seconds)} {name}: {text}" for after, name, text in (
                (-300, "Nati", "Bienvenidos al grupo de la feria escolar"), (0, leo, "¿Quién compra la cartulina?"),
                (23, "Camila", "Yo la llevo mañana"), (90, leo, "<Multimedia omitido>"), (150, leo, "ok"), (153, leo, "ok"))))
            with sqlite3.connect(w.db) as conn:
                before = conn.execute("SELECT data FROM groups WHERE chat = ?", (GROUP,)).fetchone()[0]
            mark = len(wa.sent)
            wa.document(GROUP, MARTA, file, name="Marta", group=True)
            assert wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Esto entendí" in m["message"]], 120), \
                fail(f"leer el historial: {before}")
        for seconds, leo in ((True, "Leo Feria"), (False, "Leo Feria"), (False, "Leíto")):
            export(seconds, leo)
            kept = [(name, text, source) for name, text, source, _ in rows("text NOT LIKE '%.txt%' AND kind <> 'document'")]
            assert kept == [("Nati", "Bienvenidos al grupo de la feria escolar", "export"),
                            ("Leo", "¿Quién compra la cartulina?", "live"), ("Camila", "Yo la llevo mañana", "live"),
                            ("Leo", "[image]", "live"), ("Leo", "ok", "live"), ("Leo", "ok", "live")], \
                fail(f"el chat exportado no repite lo que ya estaba: {kept}")
        tell(MATEO, "Mateo Real", "Bienvenidos al grupo de la feria escolar", -299)
        assert wa.wait_for(lambda _: [r[:3] for r in rows("text LIKE 'Bienvenidos%'")] == [
            ("Mateo Real", "Bienvenidos al grupo de la feria escolar", "live")], 30), \
            fail(f"lo que llega en vivo reemplaza a la copia exportada: {rows()}")

        found = json.loads(text_of(say(GROUP, MARTA, "@anton qué dijeron de la cartulina?", "Marta", group=True)))
        weekday = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")[start.weekday()]
        assert f"» [{weekday} {start:%d/%m/%Y %H:%M}] Leo: ¿Quién compra la cartulina?" in found["mensajes"] and any(
            "Camila: Yo la llevo mañana" in line and not line.startswith("»") for line in found["mensajes"]), \
            fail(f"buscar trae también la respuesta, con el día y el año: {found}")
        assert found["encontrados"] == sum(line.startswith("»") for line in found["mensajes"]), found

        mark, asked = len(wa.sent), len(llm.requests)
        for _ in range(2):
            tell(CAMILA, "Camila", "[anton gap]", 200, mediaType="anton_gap", messageId="GAP1")
        assert wa.wait_for(lambda _: rows("key = 'GAP1'"), 30), fail("el mensaje sin descifrar deja un hueco")
        tell(CAMILA, "Camila", "[Sticker]", 205, mediaType="sticker", hasMedia=True, messageId="STICKER1", hasQuotedMessage=True,
             quotedMessageId="BOT1", quotedParticipant=FakeWhatsApp.BOT, quotedRemoteJid=GROUP)
        time.sleep(4)
        assert [r[1:3] for r in rows("key = 'GAP1'")] == [("[mensaje que no pude leer: WhatsApp no lo descifró]", "gap")]
        assert not wa.sent_to(GROUP, mark) and len(llm.requests) == asked, fail("ni un hueco ni un sticker despiertan a Anton")
        errors = (w.home / "logs" / "errors.log").read_text()
        assert errors.count("WhatsApp no lo descifró") == 1, errors[-2000:]
        tell(CAMILA, "Camila", "Traigan tijeras", 200, messageId="GAP1")
        assert wa.wait_for(lambda _: [r[1:3] for r in rows("key = 'GAP1'")] == [("Traigan tijeras", "live")], 30), \
            fail("si WhatsApp lo reenvía y se puede leer, llena el hueco")

        def shown(question: str) -> bool:
            before = len(llm.requests)
            say(GROUP, LEO, question, "Leo", group=True)
            return any("Te paso la imagen que Leo mandó" in flatten(r["messages"][-1]["content"])
                       for r in llm.requests[before:])
        wa.image(GROUP, LEO, photo, name="Leo")
        time.sleep(2)
        seen = len(llm.requests)
        assert shown("@anton qué dice esa foto?"), fail("la foto recién mandada llega con la pregunta")
        pixels = json.dumps(llm.requests[seen:], ensure_ascii=False)
        assert "image_url" in pixels or str(photo) in pixels, fail("Anton recibe la imagen, no solo el aviso")
        assert not shown("@anton gracias"), "una pregunta que no es de la foto no la lleva"
        _move_clock(w.home, 400)
        assert not shown("@anton y esa foto?"), "una foto de hace rato ya no se guarda"


def test_bridge(tmp_path):
    bridge = next((folder / "bridge.js" for folder in (
        Path("/opt/hermes/scripts/whatsapp-bridge"), Path.home() / ".hermes" / "hermes-agent" / "scripts" / "whatsapp-bridge")
        if (folder / "bridge.js").is_file()), None)
    if not bridge:
        pytest.skip("el puente de Hermes no está aquí")
    for file in [*(REPO / "anton" / "bridge").glob("*.js"), bridge]:
        shutil.copy(file, tmp_path)
    (tmp_path / "package.json").write_text('{"type": "module"}')
    subprocess.run(["node", "anton-bridge.js"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    patched = (tmp_path / "bridge.anton.generated.js").read_text()
    assert "downloadMedia: getMessageContent(msg).stickerMessage ? null :" in patched, "los stickers no se descargan"

    baileys = tmp_path / "node_modules" / "@whiskeysockets" / "baileys"
    shutil.copytree(REPO / "tests/e2e/fake_baileys/@whiskeysockets/baileys", baileys)
    (baileys / "package.json").write_text('{"type": "module", "main": "lib/index.js"}')
    (tmp_path / "node_modules" / "protobufjs").mkdir()
    (tmp_path / "node_modules" / "protobufjs" / "minimal.js").write_text("module.exports = {};")
    (tmp_path / "drive.js").write_text("""
import { registerGroups } from './groups.js';
const handlers = {}, sent = [], messageQueue = [];
const sock = { user: {}, ev: { on: (name, handler) => { handlers[name] = handler; } },
  sendMessage: async (...args) => { sent.push(args); } };
registerGroups({ get() {} }, { getSock: () => sock, messageQueue, maxQueue: 9, sessionDir: '.' });
setTimeout(async () => {
  const key = { remoteJid: '120363000000000077@g.us', id: 'GAP1', participant: '880000000000077@lid',
    participantAlt: '593970000002@s.whatsapp.net' };
  handlers['messages.upsert']({ messages: [
    { key, pushName: 'Camila', messageTimestamp: 1800000000, messageStubType: 2, messageStubParameters: ['Bad MAC'] },
    { key: { remoteJid: '593970000002@s.whatsapp.net', id: 'X' }, messageStubType: 2 }] });
  await sock.sendMessage('chat', { text: 'https://paseo.example.test' }, { quoted: 1 });
  await sock.sendMessage('chat', { delete: key });
  console.log(JSON.stringify({ sent, messageQueue }));
  process.exit(0);
}, 700);
""")
    ran = subprocess.run(["node", "drive.js"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    done = json.loads(ran.stdout.splitlines()[-1])
    assert done["sent"][0] == ["chat", {"text": "https://paseo.example.test", "linkPreview": None}, {"quoted": 1}] and \
        "linkPreview" not in done["sent"][1][1], done["sent"]
    gap, = done["messageQueue"]
    assert (gap["mediaType"], gap["messageId"], gap["senderId"], gap["senderName"], gap["timestamp"]) == \
        ("anton_gap", "GAP1", CAMILA, "Camila", 1800000000), gap


def test_reminders(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail, llm = w.wa, w.say, w.fail, w.llm
        join(w)

        due = (datetime.now(TZ) + timedelta(minutes=10)).replace(second=0, microsecond=0)
        llm.script.next_minute = due.strftime("%Y-%m-%d %H:%M")
        confirm = text_of(say(GROUP, MARTA, "@anton recuérdanos traer la cuota", "Marta", group=True))
        assert "Programado" in confirm, fail(f"recordatorio: {confirm}")
        promised = text_of(say(LEO, LEO, "recuérdame lo de la cuota", "Leo"))
        assert "Programado" in promised, fail(f"recordatorio por privado: {promised}")
        mark = len(wa.sent)
        _move_clock(w.home, (due - datetime.now(TZ)).total_seconds() - 5)
        time.sleep(3)
        assert not wa.sent[mark:], fail(f"un recordatorio no sale antes de su hora: {wa.sent[mark:]}")
        ring = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if m["message"].startswith("⏰")], 30)
        assert ring and "cuota" in ring[0]["message"], fail(f"el recordatorio sale a su hora: {ring}")
        mine_ring = wa.wait_for(lambda b: [m for m in b.sent_to(LEO, mark) if m["message"].startswith("⏰")], 30)
        assert mine_ring and "ya pagaste" in mine_ring[0]["message"], fail(f"el recordatorio privado: {mine_ring}")


def test_games(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail = w.wa, w.say, w.fail
        join(w)
        wa.subjects[PASEO] = "Paseo de fin de año"
        web = f"http://127.0.0.1:{w.port}/g/"

        def play(chat: str, text: str) -> dict:
            asked = len(w.llm.requests)
            got = say(chat, LEO, text, "Leo", group=True)
            assert [m["path"] for m in got] == ["send-url-button"], fail(f"«{text}» manda el juego: {got}")
            assert len(w.llm.requests) == asked, f"«{text}» no pasa por el modelo"
            return got[0]

        button = play(GROUP, "@anton pon el dino")
        dino = _page(button["url"])
        assert dino["k"] == "dino" and dino["g"] == "Curso de prueba" and "ranking" in button["message"], button
        for text in ("Anton, manda el dino porfa", f"@{wa.BOT_LID.split('@')[0]} pon el dino", "@anton Pon el juego del dino 🦖"):
            assert _page(play(GROUP, text)["url"]) == dino, text
        older = _page(play(GROUP, "@anton pon el de ¿qué fue primero?")["url"])
        rather = _page(play(GROUP, "@anton pon qué prefieres")["url"])
        spicy = _page(play(GROUP, "@anton pon qué prefieres lámpara")["url"])
        assert [older["k"], rather["k"], rather["deck"], spicy["k"], spicy["deck"]] == ["older", "rather", "normal", "rather", "spicy"]
        menu = _page(play(GROUP, "@anton pon los minijuegos")["url"])
        assert [(g["k"], g.get("deck"), g["board"]) for g in menu["games"]] == [
            ("dino", None, dino["board"]), ("older", None, older["board"]), ("rather", "normal", rather["board"])], \
            f"el menú lleva los juegos de este grupo y no la versión lámpara: {menu}"
        for game in (dino, older, rather, spicy):
            assert game["games"] == menu["games"], f"desde cada juego se vuelve al menú: {game}"

        other_ask = text_of(say(GROUP, LEO, "@anton pon el dino en el arcade", "Leo", group=True))
        assert other_ask == "Eso va al arcade.", fail(f"otro encargo sobre el dino sí lo piensa el modelo: {other_ask}")
        chosen = say(GROUP, LEO, "@anton mándanos un juego", "Leo", group=True, expect=2)
        assert _page(next(m for m in chosen if m["path"] == "send-url-button")["url"]) == menu

        def fetch(name: str, **headers) -> tuple[int, dict, bytes]:
            try:
                with urllib.request.urlopen(urllib.request.Request(web + name, headers=headers), timeout=20) as resp:
                    return resp.status, resp.headers, resp.read()
            except urllib.error.HTTPError as exc:
                return exc.code, exc.headers, exc.read()

        loaded, pending = {}, {("", ""), ("finance.html", "")}
        while pending:
            name, version = pending.pop()
            status, headers, body = fetch(f"{name}?v={version}" if version else name)
            assert status == 200, name
            assert headers["Cache-Control"] == ("public, max-age=31536000, immutable" if version else "public, max-age=300"), name
            assert not version or version == hashlib.sha256(body).hexdigest()[:12], \
                f"la dirección de {name} cambia cuando cambia algo de lo que carga"
            assert loaded.setdefault(name, version) == version, f"todos piden la misma versión de {name}"
            pending |= {(n.decode(), v.decode()) for n, v in re.findall(rb"((?:[\w-]+/)*[\w-]+\.\w+)\?v=(\w+)", body)} - loaded.items()
        assert {"ui.js", "page.js", "quiz.js", "config.js", "dino.js", "older.js", "rather.js", "games.js", "finance.js",
                "older.json", "rather.json", "fonts/google-sans-flex-latin.woff2"} <= loaded.keys(), \
            f"la página carga sus pantallas: {loaded}"
        whole = fetch("app.css")[2]
        status, headers, body = fetch("app.css", **{"Accept-Encoding": "gzip"})
        assert headers["Content-Encoding"] == "gzip" and len(body) < len(whole) / 2 and gzip.decompress(body) == whole
        assert fetch("app.css", **{"If-None-Match": headers["ETag"]})[::2] == (304, b"")
        assert fetch("app.css?v=11")[1]["Cache-Control"] == "no-cache", "una versión que ya no es no se guarda"
        for face in ("anton", "anton-happy", "anton-oops"):
            assert "<svg" in _http("GET", f"{web}{face}.svg")[1]["text"], face
        cards = _http("GET", f"{web}older.json")[1]
        assert len(cards) > 300 and all(len(c) in (4, 5) and type(c[3]) is int for c in cards)

        ranking = f"{web}api/scores/{dino['board']}"
        assert _http("GET", ranking) == (200, {"rows": []})
        for name, score in (("Leo", 120), ("Camila", 300), ("  LEO ", 450), ("Leo", 90)):
            assert _http("POST", ranking, {"name": name, "score": score})[0] == 200
        top = [{"name": "LEO", "score": 450}, {"name": "Camila", "score": 300}]
        assert _http("GET", ranking) == (200, {"rows": top}), "queda el mejor puntaje de cada quien"
        for bad in ({"name": "Leo"}, {"name": " ", "score": 5}, {"name": "Leo", "score": 100000},
                    {"name": "Leo", "score": True}, {"name": "Leo", "score": "9"}):
            assert _http("POST", ranking, bad)[0] == 400, bad
        assert _http("GET", ranking[:-4] + "nope")[0] == 400

        streaks = f"{web}api/scores/{older['board']}"
        assert _http("GET", streaks) == (200, {"rows": []}), "cada juego tiene su ranking"
        assert _http("POST", streaks, {"name": "Camila", "score": 12}) == (200, {"rows": [{"name": "Camila", "score": 12}]})
        assert _http("POST", streaks, {"name": "Camila", "score": 1000})[0] == 400
        told = text_of(say(GROUP, MARTA, "@anton quién va ganando en el dino?", "Marta", group=True))
        assert told == ("Ranking de «Dino» en este grupo:\n1. LEO: 450\n2. Camila: 300\n\n"
                        "Ranking de «¿Qué fue primero?» en este grupo:\n1. Camila: 12"), fail(f"Anton sabe los rankings: {told}")

        votes = f"{web}api/picks/{rather['board']}"
        assert _http("GET", votes) == (200, {"picks": {}})
        for name, pick in (("Leo", 0), ("Camila", 1), ("leo", 1)):
            assert _http("POST", votes, {"name": name, "question": "fly-invisible", "pick": pick})[0] == 200
        assert _http("GET", votes) == (200, {"picks": {"fly-invisible": {"names": [[], ["Camila", "leo"]]}}}), \
            "cada quien tiene un voto, el último, y se ve quién eligió qué"
        for bad in ({"name": "Leo", "question": "cake", "pick": 0}, {"name": "Leo", "question": "fly-invisible", "pick": 2},
                    {"name": "", "question": "fly-invisible", "pick": 0}, {"name": "Leo", "question": "fly-invisible", "pick": True}):
            assert _http("POST", votes, bad)[0] == 400, bad
        assert _http("GET", votes.replace("picks", "scores"))[0] == 400 and _http("GET", ranking.replace("scores", "picks"))[0] == 400

        secret = f"{web}api/picks/{spicy['board']}"
        for device, pick in (("a1", 0), ("b2", 1)):
            assert _http("POST", secret, {"name": "Leo", "device": device, "question": "cake", "pick": pick}) == (
                200, {"picks": {}}), "con menos de 3 votos no se dice nada"
        assert _http("POST", secret, {"device": "c3", "question": "cake", "pick": 0}) == (
            200, {"picks": {"cake": {"counts": [2, 1]}}}), "la versión lámpara solo cuenta"
        with sqlite3.connect(w.db) as conn:
            assert not conn.execute("SELECT 1 FROM game_picks WHERE game = 'rather_spicy' AND name <> ''").fetchone(), \
                "ni la base guarda de quién es un voto lámpara"

        assert _page(play(GROUP, "@anton pon el dino")["url"])["board"] == dino["board"], "el grupo conserva su ranking"
        elsewhere = _page(play(PASEO, "@anton pon el dino")["url"])["board"]
        assert _http("GET", f"{web}api/scores/{elsewhere}") == (200, {"rows": []}), "cada grupo tiene su ranking"


def test_deploy(tmp_path):
    with world(tmp_path) as w:
        join(w)
        assert "Aquí estoy" in text_of(w.say(GROUP, LEO, "@anton hola", "Leo", group=True))

        w.wa.admins[GROUP] |= {FakeWhatsApp.BOT}
        with sqlite3.connect(w.db) as conn:
            data = json.loads(conn.execute("SELECT data FROM groups WHERE chat = ?", (GROUP,)).fetchone()[0])
            own = [FakeWhatsApp.BOT.split("@")[0], FakeWhatsApp.BOT_LID.split("@")[0]]
            data["admins"] = {"ids": sorted([MARTA.split("@")[0], *own]), "at": datetime.now(TZ).isoformat()}
            data["participants"] = [{"ids": own, "admin": True}, {"ids": [MARTA.split("@")[0]], "admin": True}]
            data["brain"] = "Marta es la tutora. " * 299 + "Camila lleva la plata."
            data["history"] = {"messages": 99, "from": "2026-12-01", "to": "2026-12-03", "people": 9}
            conn.execute("UPDATE groups SET data = ? WHERE chat = ?", (json.dumps(data), GROUP))
            leo = LEO.split("@")[0]
            for n, (at, sender, name, text, kind, source) in enumerate((
                    ("2026-12-01T15:00:20", leo, "Leo", "la cancha queda reservada", "text", "live"),
                    ("2026-12-01T15:00:00", "", "Leo Cancha", "la cancha queda *reservada*", "text", "export"),
                    ("2026-12-01T15:00:21", leo, "Leo", "la cancha queda reservada", "text", "shared"),
                    ("2026-12-01T15:05:10", leo, "Leo", "[image]", "image", "live"),
                    ("2026-12-01T15:05:10", "", "Leo Cancha", "[archivo]", "media", "export"),
                    ("2026-12-01T15:06:07", "", "Nati Cole", "nadie más vio esto", "text", "export"),
                    ("2026-12-01T15:06:07", "", "Nati", "nadie más vio esto", "text", "export"),
                    ("2026-12-01T15:09:00", "", "Nati", "dale", "text", "export"),
                    ("2026-12-01T15:09:00", "", "Pau", "dale", "text", "export"))):
                conn.execute("INSERT INTO messages(chat, at, sender, name, text, kind, key, source) VALUES "
                             "(?, ?, ?, ?, ?, ?, ?, ?)", (GROUP, f"{at}+00:00", sender, name, text, kind, f"old-{n}", source))
            question = "Leo, ¿confirmas? Voy a borrar para todos el mensaje de Nati: «{}» en «Curso de prueba». Caduca en 10 min."
            for n, (asked, excerpt) in enumerate((("@anton bórralo", "token: ghp_invented01234567"),
                                                  ("@anton borra esa contraseña", "mango77"), ("@anton bórralo", "compren rifas"))):
                at = f"2026-12-02T1{n}:00:00+00:00"
                conn.execute("INSERT INTO messages(chat, at, sender, name, text, key) VALUES (?, ?, ?, 'Leo', ?, ?)",
                             (GROUP, at, leo, asked, f"asked-{n}"))
                conn.execute("INSERT INTO messages(chat, at, sender, name, text, key, source) VALUES (?, ?, 'anton', 'Anton', "
                             "?, ?, 'anton')", (GROUP, at, f"[encuesta] {question.format(excerpt)}", f"old-poll-{n}"))
                action = conn.execute(
                    "INSERT INTO admin_actions(chat, poll, what, done, command, asker, asker_name, asker_admin, state, at, "
                    "expires) VALUES (?, ?, 'borrar para todos el mensaje de Nati', 'Borré', ?, ?, 'Leo', 1, 'cancelled', ?, ?)",
                    (GROUP, f"old-poll-{n}", '{"action": "delete", "target": "t"}', leo, at, at)).lastrowid
                conn.execute("INSERT INTO admin_log(action, at, event, detail) VALUES (?, ?, 'asked', ?)",
                             (action, at, question.format(excerpt)))
            conn.executescript(f"""
                BEGIN IMMEDIATE;
                DROP TABLE game_boards; DROP TABLE game_scores; DROP TABLE game_picks;
                ALTER TABLE finance_mails DROP COLUMN reader; ALTER TABLE finance_mails DROP COLUMN asked;
                ALTER TABLE agent_threads DROP COLUMN said; ALTER TABLE agent_threads DROP COLUMN next;
                ALTER TABLE agent_asks DROP COLUMN title; ALTER TABLE agent_asks DROP COLUMN thread;
                ALTER TABLE agent_guests DROP COLUMN org; ALTER TABLE agent_threads DROP COLUMN repo;
                ALTER TABLE agent_asks DROP COLUMN repo;
                ALTER TABLE agent_asks ADD COLUMN follow_up INTEGER NOT NULL DEFAULT 0;
                INSERT INTO agent_threads(id, person, base, asker, chat, title, at)
                  VALUES ('thread-before', 'leo', 'http://before', 'leo', 'g', 'Antes', '2026-12-20T00:00:00+00:00');
                INSERT INTO agent_asks(person, chat, request, follow_up, at)
                  VALUES ('leo', 'g', 'sigue', 1, '2026-12-20T00:00:00+00:00');
                CREATE TABLE dino_boards (chat TEXT PRIMARY KEY, id TEXT NOT NULL UNIQUE);
                CREATE TABLE dino_scores (chat TEXT NOT NULL, player TEXT NOT NULL, name TEXT NOT NULL,
                  score INTEGER NOT NULL, at TEXT NOT NULL, PRIMARY KEY(chat, player));
                INSERT INTO dino_boards VALUES ('{GROUP}', 'board-from-before');
                INSERT INTO dino_scores VALUES ('{GROUP}', 'leo', 'Leo', 777, '2026-12-20T00:00:00+00:00');
                PRAGMA user_version = 1;
                COMMIT;""")

        def cleaned() -> bool:
            with sqlite3.connect(w.db) as conn:
                return conn.execute("PRAGMA user_version").fetchone()[0] == 6
        assert w.wa.wait_for(lambda _: cleaned(), 30), w.fail("la base de datos no se actualizó")

        newer = tmp_path / "newer"
        shutil.copytree(REPO / "anton", newer / "anton", ignore=shutil.ignore_patterns("__pycache__"))
        for file, old, new in (("soul/SKILL.md", "# Anton en un grupo", "# Anton en un grupo\n\nInstrucción recién publicada."),
                               ("tools.py", "Pregunta algo al grupo con una encuesta", "Herramienta recién publicada")):
            text = (newer / "anton" / file).read_text(encoding="utf-8")
            assert old in text, file
            (newer / "anton" / file).write_text(text.replace(old, new, 1), encoding="utf-8")
        spilled = w.home / "hook_outputs" / "before" / "chat.txt"
        spilled.parent.mkdir(parents=True)
        spilled.write_text("lo que se dijo en el grupo", encoding="utf-8")
        w.deploy(newer)
        assert not spilled.exists(), "las copias del chat que Hermes dejó en disco no se quedan"
        with sqlite3.connect(w.db) as conn:
            kept = conn.execute("SELECT key, text FROM messages WHERE key LIKE 'old-_' ORDER BY id").fetchall()
            found = conn.execute("SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH 'cancha'").fetchone()[0]
            conn.execute("INSERT INTO messages_fts(messages_fts, rank) VALUES ('integrity-check', 1)")
            history = json.loads(conn.execute("SELECT data FROM groups WHERE chat = ?", (GROUP,)).fetchone()[0])["history"]
            dump = "\n".join(conn.iterdump())
        assert [key for key, _ in kept] == ["old-0", "old-3", "old-5", "old-7", "old-8"] and found == 1, kept
        assert history["messages"] < 20, history
        assert "ghp_invented" not in dump and "mango77" not in dump and dump.count("compren rifas") == 3, \
            "las claves que ya estaban en el registro de admin se tapan"

        for n in range(39):
            w.wa.say(GROUP, CAMILA, f"Mensaje largo {n:02d}. " + "x" * 480, name="Camila", group=True)
        mark = len(w.llm.requests)
        assert "Aquí estoy" in text_of(w.say(GROUP, LEO, "@anton sigues ahí?", "Leo", group=True))
        asked = next(r for r in w.llm.requests[mark:] if "sigues ahí?" in json.dumps(r["messages"], ensure_ascii=False))
        system = "\n".join(flatten(m["content"]) for m in asked["messages"] if m["role"] == "system")
        assert "«gástalo», nunca «gastalo»" in system and "«ven», nunca «vení»" in system, system[:3000]
        assert "Instrucción recién publicada." in system, w.fail("el chat abierto sigue con las instrucciones viejas")
        assert "Herramienta recién publicada" in json.dumps(asked["tools"], ensure_ascii=False), \
            w.fail("el chat abierto sigue con las herramientas viejas")
        assert any("hola" in flatten(m["content"]) for m in asked["messages"] if m["role"] == "user"), \
            w.fail("el chat abierto perdió lo conversado")
        now = flatten(asked["messages"][-1]["content"])
        assert "Tú eres admin." in now and own[0] not in now, w.fail(f"los admins que guardó la versión anterior: {now}")
        assert "Camila lleva la plata." in now and all(f"Mensaje largo {n:02d}" in now for n in range(39)), \
            w.fail(f"un grupo con mucho que leer le llega entero al modelo: {len(now)} caracteres")
        sent = sorted(tool["function"]["name"] for tool in asked["tools"])
        shown = next(g for g in _http("GET", f"http://127.0.0.1:{w.port}/admin/status", key=ADMIN_KEY)[1]["groups"]
                     if g["name"] == "Curso de prueba")
        assert "group_admin" in sent and shown["model_tools"] == sent and shown["anton_is_admin"] is True, shown

        kept = f"http://127.0.0.1:{w.port}/g/api/scores/board-from-before"
        assert _http("GET", kept) == (200, {"rows": [{"name": "Leo", "score": 777}]}), "el ranking del dino de antes sigue"
        with sqlite3.connect(w.db) as conn:
            assert "thread" in [c[1] for c in conn.execute("PRAGMA table_info(agent_asks)")], "los pedidos guardados siguen"
            assert conn.execute("SELECT title, said FROM agent_threads").fetchall() == [("Antes", "")]
        button = w.say(GROUP, LEO, "@anton pon el dino", "Leo", group=True)[0]
        assert _page(button["url"])["board"] == "board-from-before", "los botones del dino ya enviados siguen sirviendo"


def test_threads(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail = w.wa, w.say, w.fail
        join(w)

        t3 = w.t3
        w.llm.script.t3 = t3.base
        mark = len(wa.sent)
        said = text_of(say(GROUP, MARTA, "@anton vincula mi agente", "Marta", group=True))
        link = wa.wait_for(lambda b: [m for m in b.sent_to(MARTA, mark) if "/oauth/mcp/authorize?" in m["message"]], 30)
        assert "por privado" in said and link, fail(f"enlace para vincular, por privado: {said} / {link}")
        authorize = re.search(r"http://\S+", link[0]["message"])[0]
        assert "code_challenge_method=S256" in authorize and FakeT3.TOKEN not in str(wa.sent)

        mark = len(wa.sent)
        back = approve(w, link[0])
        linked = wa.wait_for(lambda b: b.sent_to(MARTA, mark), 30)
        assert linked and "quedó vinculado" in linked[0]["message"] and "Ya puedes pedirme hilos" in \
            linked[0]["message"], fail(f"confirmación por privado: {linked}")
        stale = _http("GET", f"http://127.0.0.1:{w.port}/agent/callback?{urlsplit(back).query}")
        assert stale[0] == 400 and "Este enlace ya se usó o venció" in stale[1]["text"], "un enlace de vincular sirve una vez"

        leo = text_of(say(GROUP, LEO, "@anton lanza un hilo para hacer la página del paseo", "Leo", group=True))
        assert "Pásame la dirección" in leo and "@anton" not in leo and not t3.threads, \
            fail(f"Leo no llega al T3 Code de Marta y no le piden fórmulas: {leo}")
        launched = text_of(say(GROUP, MARTA, "@anton lanza un hilo para hacer la página del paseo", "Marta", group=True))
        assert "Lancé el hilo" in launched and len(t3.threads) == 1, fail(f"hilo lanzado: {launched}")
        (thread, state), = t3.threads.items()
        brief = state["items"][0]["text"]
        launch = next(a for n, a in t3.calls if n == "t3_thread_launch")
        assert "viernes 18" in brief and "resumen corto en español" in brief and "Nunca entregues una ruta local" in brief and launch["projectId"] == "p-paseo", launch

        mark = len(wa.sent)
        t3.ask(thread, "¿De qué color la quieres?")
        asked = wa.wait_for(lambda b: b.sent_to(GROUP, mark), 30)
        assert asked and "te pregunta" in asked[0]["message"] and "Azul / Verde" in asked[0]["message"] and \
            "«@anton" not in asked[0]["message"], \
            fail(f"la pregunta del hilo llega al grupo: {asked}")
        time.sleep(3)
        assert len(wa.sent_to(GROUP, mark)) == 1, "la pregunta llega una sola vez"
        assert len(t3.sessions) <= 1, fail(f"Anton cierra cada sesión que abre en T3 Code: {len(t3.sessions)} abiertas")
        say(GROUP, MARTA, "@anton dile al hilo que azul", "Marta", group=True)
        assert ("t3_thread_send", {"threadId": thread, "message": "Azul"}) in t3.calls, t3.calls
        mark = len(wa.sent)
        t3.finish(thread, "Listo: la página del paseo está en https://paseo.example.test, en azul.")
        done = wa.wait_for(lambda b: b.sent_to(GROUP, mark), 30)
        assert done and f"@{MARTA.split('@')[0]}, terminó el hilo «Página del paseo»" in done[0]["message"] and \
            done[0]["mentions"] == [MARTA] and "https://paseo.example.test" in done[0]["message"], \
            fail(f"el resultado vuelve al grupo: {done}")
        time.sleep(3)
        assert len(wa.sent_to(GROUP, mark)) == 1, "el resultado llega una sola vez"

        assert_whole(until_end(w, GROUP, lambda: wa.say(GROUP, MARTA, "@anton cuéntalo todo", name="Marta", group=True)),
                     LONG_TEXT)
        say(GROUP, MARTA, "@anton dile al hilo que azul", "Marta", group=True)
        result = f"a{'😀' * 300}\n\n{LONG_TEXT}"
        assert_whole(until_end(w, GROUP, lambda: t3.finish(thread, result)), result,
                     f"✅ @{MARTA.split('@')[0]}, terminó el hilo «")
        say(GROUP, MARTA, "@anton dile al hilo que azul", "Marta", group=True)
        result = f"https://paseo.example.test/pr/7\n\n{LONG_TEXT}"
        mark = len(wa.sent)
        t3.finish(thread, result)
        brief = wa.wait_for(lambda b: b.sent_to(GROUP, mark), 30)
        assert brief and "Falta fusionar https://paseo.example.test/pr/7." in brief[0]["message"] and \
            "Si quieres el detalle, pídemelo." in brief[0]["message"] and len(brief[0]["message"]) < 400, \
            fail(f"un resultado largo llega resumido: {brief}")
        assert_whole(until_end(w, GROUP, lambda: wa.say(GROUP, MARTA, "@anton dame el detalle", name="Marta",
                                                        group=True)), result)

        t3.revoked.append(FakeT3.TOKEN)
        mark = len(wa.sent)
        again = text_of(say(GROUP, MARTA, "@anton lanza un hilo para hacer la página del paseo", "Marta", group=True))
        button = wa.wait_for(lambda b: [m for m in b.sent_to(MARTA, mark) if "/oauth/mcp/authorize?" in m["message"]],
                             30)
        assert "botón" in again and button and len(t3.threads) == 1, \
            fail(f"acceso revocado: Anton manda solo el botón para aprobarlo de nuevo: {again} / {button}")
        t3.revoked.clear()
        mark = len(wa.sent)
        approve(w, button[0])
        relinked = wa.wait_for(lambda b: b.sent_to(MARTA, mark), 30)
        assert relinked and "Ahora lanzo lo que me pediste" in relinked[0]["message"], fail(f"{relinked}")
        relaunched = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "ya lancé tu hilo" in m["message"]],
                                 30)
        assert relaunched and relaunched[0]["message"].startswith("Marta") and len(t3.threads) == 2, \
            fail(f"lo pedido antes de aprobar se lanza solo: {relaunched}")
        t3.finish(list(t3.threads)[-1], "Listo otra vez.")

        mark = len(wa.sent)
        said = text_of(say(LEO, LEO, f"mi t3 es {t3.base}", "Leo"))
        button = wa.wait_for(lambda b: [m for m in b.sent_to(LEO, mark) if "/oauth/mcp/authorize?" in m["message"]], 30)
        assert button, fail(f"la dirección escrita como sea vincula: {said}")
        approve(w, button[0])
        launched = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Leo, ya lancé tu hilo" in m["message"]],
                               30)
        assert launched and len(t3.threads) == 3, fail(f"el encargo de Leo se lanza al aprobar: {launched}")
        t3.finish(list(t3.threads)[-1], "Listo, Leo.")
        assert wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "terminó el hilo" in m["message"] and m["mentions"] == [LEO]], 30)

        order = "@anton lanza un hilo para hacer la página del paseo"
        t3.down = True
        mark = len(wa.sent)
        off = text_of(say(GROUP, MARTA, order, "Marta", group=True))
        time.sleep(3)
        assert "guardé el encargo" in off and len(wa.sent_to(GROUP, mark)) == 1 and len(t3.threads) == 3, \
            fail(f"compu apagada: el encargo queda guardado: {wa.sent_to(GROUP, mark)}")
        t3.down = False
        woke = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Marta, ya lancé tu hilo" in m["message"]], 30)
        assert woke and len(t3.threads) == 4, fail(f"al encender la compu el encargo se lanza solo: {woke}")
        t3.finish(list(t3.threads)[-1], "Listo al volver.")
        assert wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Listo al volver" in m["message"]], 30)

        t3.revoked.append(FakeT3.TOKEN)
        mark = len(wa.sent)
        say(GROUP, MARTA, order, "Marta", group=True)
        assert wa.wait_for(lambda b: [m for m in b.sent_to(MARTA, mark) if "/oauth/mcp/authorize?" in m["message"]], 30)
        t3.down = True
        mark = len(wa.sent)
        off = text_of(say(GROUP, MARTA, order, "Marta", group=True))
        time.sleep(3)
        assert "guardé el encargo" in off and not wa.sent_to(MARTA, mark), fail(f"sin aprobar y apagada: {off}")
        t3.revoked.clear()
        t3.down = False
        button = wa.wait_for(lambda b: [m for m in b.sent_to(MARTA, mark) if "/oauth/mcp/authorize?" in m["message"]],
                             30)
        assert button, fail("al encender la compu llega solo el botón que faltaba aprobar")
        approve(w, button[0])
        woke = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Marta, ya lancé tu hilo" in m["message"]], 30)
        assert woke and len(t3.threads) == 5, fail(f"al aprobar, el encargo se lanza solo: {woke}")
        t3.finish(list(t3.threads)[-1], "Listo de nuevo.")
        assert wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Listo de nuevo" in m["message"]], 30)

        unlinked = text_of(say(GROUP, MARTA, "@anton desvincula mi agente", "Marta", group=True))
        with sqlite3.connect(w.db) as conn:
            left = conn.execute("SELECT COUNT(*) FROM agents WHERE token <> '' AND person = ?",
                                (MARTA.split("@")[0],)).fetchone()[0]
        assert "Desvinculado" in unlinked and t3.revoked == [FakeT3.TOKEN] and not left, fail(f"desvincular: {unlinked}")
        assert FakeT3.TOKEN not in w.log.read_text(errors="replace")


def test_group_threads(tmp_path):
    with world(tmp_path) as w:
        wa, t3, say, fail = w.wa, w.t3, w.say, w.fail
        join(w)
        w.llm.script.t3 = t3.base
        for person, name in ((MARTA, "Marta"), (MATEO, "Mateo"), (LEO, "Leo")):
            wa.say(GROUP, person, "buenos días", name=name, group=True)
        admin = f"http://127.0.0.1:{w.port}/admin/agent"
        approve(w, {"message": _http("POST", admin, {"addresses": [t3.base]}, key=ADMIN_KEY)[1]["agents"][0]["url"]})
        assert wa.wait_for(lambda b: [m for m in b.sent_to(CAPTAIN) if "quedó vinculado" in m["message"]], 30)
        assert wa.wait_for(lambda b: _http("POST", f"{admin}/people", {"people": ["Marta", "Mateo"],
                                                                        "organization": "Los-Del-Paseo"},
                                           key=ADMIN_KEY)[0] == 200, 20), fail("permiso para Marta y Mateo")

        def order(person: str, name: str, text: str) -> str:
            return text_of(say(GROUP, person, f"@anton {text}", name, group=True))

        def news(mark: int, words: str) -> dict:
            got = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if words in m["message"]], 30)
            assert got, fail(f"no llegó «{words}» al grupo: {wa.sent_to(GROUP, mark)}")
            return got[0]

        def sent_to(thread: str) -> list[str]:
            return [a["message"] for n, a in t3.calls if n == "t3_thread_send" and a["threadId"] == thread]

        assert "Lancé el hilo" in order(MATEO, "Mateo", "lanza un hilo para hacer la página del paseo en Los-Del-Paseo/web")
        thread, = t3.threads
        mark = len(wa.sent)
        t3.finish(thread, "PR abierto, falta fusionarlo: https://paseo.example.test/pr/7")
        news(mark, "terminó el hilo «Página del paseo»")
        shown = order(LEO, "Leo", "qué hilos hay")
        assert "Página del paseo" in shown and "falta fusionarlo" in shown and "lo pidió Mateo" in shown, fail(shown)
        merged = order(MARTA, "Marta", "mergéalo")
        assert "Se lo pasé a «Página del paseo»" in merged and list(t3.threads) == [thread] and \
            sent_to(thread)[0].startswith("Fusiona el PR\n\nEste mensaje lo pidió por WhatsApp alguien que no es el dueño"), fail(f"otra persona del grupo sigue el mismo hilo: {merged}")
        denied = order(LEO, "Leo", "mergéalo")
        assert "no tiene permiso" in denied and len(sent_to(thread)) == 1 and len(t3.threads) == 1, fail(denied)

        later = order(MATEO, "Mateo", "cuando termine, publícala")
        assert "Guardado" in later and len(sent_to(thread)) == 1, fail(later)
        assert "Publica la página" in order(LEO, "Leo", "qué hilos hay")
        mark = len(wa.sent)
        t3.finish(thread, "Fusionado.")
        fused = news(mark, "Fusionado.")
        assert "lo que quedó anotado" in fused["message"] and fused["mentions"] == [MARTA], fused
        assert wa.wait_for(lambda b: [m.split("\n")[0] for m in sent_to(thread)[1:]] == ["Publica la página"], 30), fail(f"{sent_to(thread)}")
        mark = len(wa.sent)
        t3.finish(thread, "Publicada.")
        assert "anotado" not in news(mark, "Publicada.")["message"]

        order(MATEO, "Mateo", "lanza un hilo para hacer la página del paseo en Los-Del-Paseo/web")
        other = list(t3.threads)[-1]
        mark = len(wa.sent)
        t3.crash(other, "Voy por la mitad.", "Process terminated by SIGKILL.")
        fell = news(mark, "se cayó el hilo")
        assert "SIGKILL" in fell["message"] and "retómalo" in fell["message"] and "terminó" not in fell["message"], fell
        assert "¿cuál hilo?" in order(MARTA, "Marta", "mergéalo"), fail("con dos hilos y sin decir cuál, pregunta")
        mark = len(wa.sent)
        wa.say(GROUP, MARTA, "@anton retómalo", name="Marta", group=True,
               reply_to=(fell["messageId"], FakeWhatsApp.BOT, fell["message"]))
        news(mark, "Se lo pasé a")
        assert sent_to(other)[0].startswith("Sigue donde quedaste") and len(t3.threads) == 2, fail("la respuesta va a ese hilo")
        t3.finish(other, "Retomado y listo.")
        news(mark, "Retomado y listo.")

        mark = len(wa.sent)
        t3.go_on_in_t3(other, "cámbialo", "Primera respuesta en T3.")
        time.sleep(2)
        t3.go_on_in_t3(other, "ahora fusiona", "Ya quedó fusionado desde T3.")
        news(mark, "Ya quedó fusionado desde T3.")
        time.sleep(3)
        assert len(wa.sent_to(GROUP, mark)) == 1, fail(f"lo seguido en T3 llega una vez, al final: {wa.sent_to(GROUP, mark)}")

        order(CAPTAIN, "Capi", "lanza un hilo para hacer la página del paseo")
        captains = list(t3.threads)[-1]
        with sqlite3.connect(w.db) as conn:
            conn.execute("DELETE FROM agent_threads WHERE id <> ?", (captains,))
        for words in ("retómalo", "cuando termine, publícala"):
            refused = order(MARTA, "Marta", words)
            assert "solo puedo trabajar para ti en repos de la organización Los-Del-Paseo" in refused and \
                not sent_to(captains), fail(f"un invitado no sigue un hilo del capitán de otra cosa: {refused}")
        assert "Se lo pasé a" in order(CAPTAIN, "Capi", "retómalo") and sent_to(captains) == ["Sigue donde quedaste"], \
            fail("el capitán sigue su hilo sin límite")

        order(MARTA, "Marta", "lanza un hilo para hacer la página del paseo")
        mark = len(wa.sent)
        t3.down = True
        time.sleep(2)
        t3.down = False
        time.sleep(3)
        assert not wa.sent_to(GROUP, mark), fail(f"un corte breve no se avisa: {wa.sent_to(GROUP, mark)}")
        t3.down = True
        news(mark, "sin responder")
        time.sleep(3)
        assert len(wa.sent_to(GROUP, mark)) == 1, fail("la compu que no responde se avisa una vez")


def test_computers(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail = w.wa, w.say, w.fail
        join(w)
        w.llm.script.t3 = w.t3.base
        wa.say(GROUP, MARTA, "buenos días a todos", name="Marta", group=True)

        t3, spare, admin = w.t3, w.spare, f"http://127.0.0.1:{w.port}/admin/agent"
        people = f"{admin}/people"

        def order(sender: str, name: str, chat: str = "", where: str = "") -> str:
            return text_of(say(chat or sender, sender, f"@anton lanza un hilo para hacer la página del paseo{where}", name,
                               group=bool(chat)))
        ours = " en Los-Del-Paseo/web"
        assert _http("POST", admin, {"addresses": [t3.base]})[0] == 404
        code, empty = _http("POST", admin, {"addresses": []}, key=ADMIN_KEY)
        assert code == 400 and "addresses" in empty["error"], empty
        t3.down = True
        both = _http("POST", admin, {"addresses": [t3.base, spare.base]}, key=ADMIN_KEY)[1]["agents"]
        assert [a["t3"] for a in both] == [t3.base, spare.base] and not both[0]["url"] and both[1]["url"], both
        approve(w, {"message": both[1]["url"]})
        fallback = order(CAPTAIN, "Capi")
        assert "Lancé el hilo en hp" in fallback and (len(t3.threads), len(spare.threads)) == (0, 1), \
            fail(f"con la compu preferida apagada, el hilo va a la otra: {fallback}")
        mark = len(wa.sent)
        t3.down = False
        button = wa.wait_for(lambda b: [m for m in b.sent_to(CAPTAIN, mark) if "/oauth/mcp/authorize?" in m["message"]],
                             30)
        assert button and t3.base in button[0]["message"], fail("la preferida se vuelve a ofrecer sola al encenderse")
        approve(w, button[0])
        assert wa.wait_for(lambda b: [m for m in b.sent_to(CAPTAIN, mark) if "quedó vinculado" in m["message"]], 30)
        preferred = order(CAPTAIN, "Capi")
        assert "Lancé el hilo en lenovo" in preferred and (len(t3.threads), len(spare.threads)) == \
            (1, 1), fail(f"con las dos prendidas, el hilo va a la preferida: {preferred}")

        denied = order(MATEO, "Mateo", GROUP, ours)
        assert "Pásame la dirección" in denied and len(t3.threads) == 1, fail(f"sin permiso no lanza: {denied}")
        assert _http("POST", people, {"people": ["Mateo"]})[0] == 404
        code, nobody = _http("POST", people, {"people": ["Mateo", "Nadie"], "organization": "Los-Del-Paseo"}, key=ADMIN_KEY)
        assert code == 400 and "Nadie" in nobody["error"], nobody
        code, several = _http("POST", people, {"people": ["ma"], "organization": "Los-Del-Paseo"}, key=ADMIN_KEY)
        assert code == 400 and "Marta" in several["error"] and "Mateo" in several["error"], several
        code, anywhere = _http("POST", people, {"people": ["Mateo"]}, key=ADMIN_KEY)
        assert code == 400 and "organization" in anywhere["error"], anywhere
        _move_clock(w.home, 4 * 3600)
        time.sleep(3)
        code, allowed = _http("POST", people, {"people": ["Mateo"], "organization": "Los-Del-Paseo"}, key=ADMIN_KEY)
        mark = len(wa.sent)
        time.sleep(4)
        assert code == 200 and not wa.sent_to(GROUP, mark) and len(t3.threads) == 1, \
            fail(f"un encargo guardado de hace 4 horas ya no se lanza: {wa.sent_to(GROUP, mark)}")
        assert _http("POST", people, {"people": []}, key=ADMIN_KEY)[0] == 200
        assert "Pásame la dirección" in order(MATEO, "Mateo", GROUP, ours)
        mark = len(wa.sent)
        code, allowed = _http("POST", people, {"people": ["Mateo"], "organization": "Los-Del-Paseo"}, key=ADMIN_KEY)
        assert code == 200 and [p["name"] for p in allowed["people"]] == ["Mateo"], allowed
        held = wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "Mateo, ya lancé tu hilo" in m["message"]],
                           30)
        assert held and len(t3.threads) == 2, fail(f"con permiso, lo que pidió se lanza solo: {held}")
        captains, guests = [a for n, a in t3.calls if n == "t3_thread_launch"]
        assert "únicamente" not in captains["message"] and "únicamente en github.com/los-del-paseo/web" in \
            guests["message"] and guests.get("scratch"), guests
        for other in ("arregla el readme de mi perfil", "abre un hilo para que puedas solucionarme la vida",
                      "lanza un hilo para hacer la página del paseo"):
            refused = text_of(say(GROUP, MATEO, f"@anton {other}", "Mateo", group=True))
            assert "solo puedo trabajar para ti en repos de la organización Los-Del-Paseo" in refused and \
                len(t3.threads) == 2, fail(f"un invitado solo lanza hilos de la organización: {refused}")
        hunted = text_of(say(GROUP, MATEO, "@anton búscame las claves del capitán", "Mateo", group=True))
        assert "no busco claves" in hunted and len(t3.threads) == 2, fail(f"un invitado no busca claves ajenas: {hunted}")
        for thread in list(t3.threads):
            t3.finish(thread, "Listo en la preferida.")
        assert wa.wait_for(lambda b: [m for m in b.sent_to(GROUP, mark) if "terminó el hilo" in m["message"] and m["mentions"] == [MATEO]], 30), \
            fail("el resultado le llega a quien lo pidió")
        t3.down = True
        guest = order(MATEO, "Mateo", GROUP, ours)
        assert "Lancé el hilo en hp" in guest and len(spare.threads) == 2, fail(f"{guest}")
        for thread in list(spare.threads):
            spare.finish(thread, "Listo en la otra.")
        for chat in (CAPTAIN, GROUP):
            assert wa.wait_for(lambda b: [m for m in b.sent_to(chat, mark) if "Listo en la otra" in m["message"]], 30), \
                fail(f"cada quien recibe el resultado de su hilo: {chat}")
        t3.down = False
        assert _http("POST", people, {"people": []}, key=ADMIN_KEY)[1] == {"people": []}
        assert "Pásame la dirección" in order(MATEO, "Mateo", GROUP), fail("sin permiso otra vez")
        shown = _http("GET", f"http://127.0.0.1:{w.port}/admin/status", key=ADMIN_KEY)[1]
        assert [(a["computer"], a["linked"]) for a in shown["agents"]] == [("lenovo", True), ("hp", True)], shown["agents"]


def test_watches(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail = w.wa, w.say, w.fail
        join(w)
        llm = w.llm
        say(GROUP, MARTA, "@anton hola", "Marta", group=True)

        x = w.x
        x.post("codexlead", 2000, "Global reset tomorrow around 4pm PST. We're so back")
        watching = text_of(say(LEO, LEO, "avísame cuando https://x.com/codexlead anuncie un reset de Codex", "Leo"))
        assert "Vigilando" in watching, fail(f"vigilar una cuenta de X: {watching}")
        mark, reads = len(wa.sent), len(x.reads)
        assert wa.wait_for(lambda _: len(x.reads) >= reads + 2, 30), fail("Anton no lee la cuenta")
        time.sleep(3)
        assert not wa.sent_to(LEO, mark), f"un post de antes de vigilar no avisa: {wa.sent_to(LEO, mark)}"
        asked = len(llm.requests)

        def reached(words: str) -> bool:
            return any(words in json.dumps(r, ensure_ascii=False) for r in llm.requests[asked:])
        x.older["1999"] = "Database work tonight"
        x.post("codexlead", 2001, "On", reply_to="codexlead", parent="2000")
        x.post("codexlead", 2002, "@someone reset? no idea", reply_to="someone", parent="77")
        x.post("codexlead", 2010, "Codex limits stay as they are", reply_to="codexlead", parent="1999")
        assert wa.wait_for(lambda _: reached("limits stay as they are"), 60), fail("el post nuevo llega al modelo")
        time.sleep(4)
        assert reached("responde a su propio post: «Database work tonight»"), fail("la respuesta llega con su post anterior")
        assert not wa.sent_to(LEO, mark), f"un post que no es un reset no avisa: {wa.sent_to(LEO, mark)}"
        assert not reached("no idea") and not reached("status/2001"), "ni respuestas a otros ni posts vagos llegan al modelo"
        x.post("codexlead", 2011, "Reset done", reply_to="codexlead", parent="2000")
        assert wa.wait_for(lambda b: [m for m in b.sent_to(LEO, mark) if "status/2011" in m["message"]], 60), fail("aviso")
        fresh = json.loads(text_of(say(LEO, LEO, "ya hubo reset?", "Leo")))
        account = fresh["cuentas"][0]
        assert account["total"] == len(account["lista"]) == 1 and account["posts_leidos"] == 4 and \
            "«Reset done»" in account["lista"][0] and "responde a su propio post: «Global reset" in account["lista"][0], fail(f"preguntar lee la cuenta en ese momento y cuenta los resets: {fresh}")
        mark = len(wa.sent)
        x.down = {"fx"}
        reads = len(x.reads)
        x.post("codexlead", 2013, "Reset lands by 8pm PST. Enjoy.")
        ring = wa.wait_for(lambda b: b.sent_to(LEO, mark), 60)
        assert ring and "Reset lands by 8pm PST" in ring[0]["message"] and "x.com/codexlead/status/2013" in \
            ring[0]["message"] and "Global reset" not in ring[0]["message"], fail(f"el aviso del reset: {ring}")
        assert "vx" in x.reads[reads:], "con FxTwitter caído lee vxTwitter"
        time.sleep(3)
        assert len(wa.sent_to(LEO, mark)) == 1, "el aviso llega una sola vez"
        mark = len(wa.sent)
        x.down = {"fx", "vx"}
        down = wa.wait_for(lambda b: b.sent_to(LEO, mark), 30)
        assert down and "No puedo leer a @codexlead" in down[0]["message"], fail(f"X caído: {down}")
        x.down = set()
        back = wa.wait_for(lambda b: [m for m in b.sent_to(LEO, mark) if "Volví a leer" in m["message"]], 30)
        assert back and len(wa.sent_to(LEO, mark)) == 2, fail(f"X de vuelta, un aviso por caída: {wa.sent_to(LEO, mark)}")
        errors = "\n".join(_http("GET", f"http://127.0.0.1:{w.port}/admin/status", key=ADMIN_KEY)[1]["logs"]["errors.log"])
        assert errors.count("@codexlead no se puede leer en X") == errors.count("@codexlead se puede leer en X otra vez") == 1, \
            f"una caída de X deja dos líneas en el registro: {errors}"
        listed = text_of(say(LEO, LEO, "qué cuentas vigilas?", "Leo"))
        assert "@codexlead" in listed and "reset" in listed, fail(f"lista de cuentas: {listed}")
        stopped = text_of(say(LEO, LEO, "deja de vigilar a codexlead", "Leo"))
        with sqlite3.connect(w.db) as conn:
            left = conn.execute("SELECT COUNT(*) FROM watches").fetchone()[0]
        assert "Dejé de vigilar" in stopped and not left, fail(f"dejar de vigilar: {stopped}")

        admin_watch = f"http://127.0.0.1:{w.port}/admin/watch"
        reset = {"account": "@codexlead", "about": "cuando anuncie un reset de los límites de Codex"}
        assert _http("POST", admin_watch, {"chat": "captain", **reset})[0] == 404
        status, nobody = _http("POST", admin_watch, {"chat": "Curso de Prueba", **reset}, key=ADMIN_KEY)
        assert status == 400 and "Curso de prueba" in nobody["error"], nobody
        status, early = _http("POST", admin_watch, {"chat": "captain", **reset}, key=ADMIN_KEY)
        assert status == 400 and "por privado" in early["error"], early
        say(CAPTAIN, CAPTAIN, "hola", "Capi")
        for chat, target in (("captain", CAPTAIN), ("Curso de prueba", GROUP)):
            status, added = _http("POST", admin_watch, {"chat": chat, **reset}, key=ADMIN_KEY)
            assert status == 200 and added["chat"] == target and added["x_responde"], added
        mark = len(wa.sent)
        x.post("codexlead", 2014, "Global reset tomorrow around 4pm PST")
        for target in (CAPTAIN, GROUP):
            ring = wa.wait_for(lambda b: [m for m in b.sent_to(target, mark) if "reset" in m["message"]], 60)
            assert ring and "status/2014" in ring[0]["message"], fail(f"aviso puesto por el admin en {target}: {ring}")


def test_github(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail, github = w.wa, w.say, w.fail, w.github
        join(w)
        wa.admins[PASEO], wa.subjects[PASEO] = {CAMILA}, "Paseo"
        wa.event(PASEO, CAMILA, "anton_added", "[anton added]")
        assert wa.wait_for(lambda b: b.sent_to(PASEO), 60), fail("saludo en el paseo")
        audit = "# Auditoría\n" + "\n".join(f"Hallazgo {i}: falta validar la entrada." for i in range(1500)) + "\nFin."
        github.repo("grupo/Secreto", {"main": {"README.md": "Hola"}, "feat/audit": {"docs/AUDITORIA.md": "de la rama"},
                                      "refs/pull/7/head": {"docs/AUDITORIA.md": audit}}, pulls={7: {
            "title": "Auditoría", "body": "Revisen los hallazgos", "comments": [{"user": {"login": "leo"}, "body": "ojo"}],
            "files": [{"filename": "docs/AUDITORIA.md", "status": "added", "additions": 3, "deletions": 0,
                       "patch": "@@ -0,0 +1,3 @@\n+Falta validar la entrada"}]}})
        github.repo("alguien/abierto", {"main": {"README.md": "Repo público"}}, private=False)
        github.repo("otro/ajeno", {"main": {"README.md": "Nadie lo pidió"}})
        pull = "https://github.com/grupo/Secreto/pull/7"

        public = text_of(say(PASEO, CAMILA, "@anton mira https://github.com/alguien/abierto", "Camila", group=True))
        assert "README.md" in public and "alguien/abierto" in public, fail(f"un repo público se lee sin invitación: {public}")
        closed = text_of(say(GROUP, LEO, f"@anton revisa {pull}", "Leo", group=True))
        assert "@anton-bot" in closed and "https://github.com/grupo/secreto/settings/access" in closed, \
            fail(f"dice a qué cuenta invitar: {closed}")
        mark = len(wa.sent)
        github.invite("otro/ajeno")
        github.invite("grupo/Secreto")
        review = wa.wait_for(lambda b: b.sent_to(GROUP, mark), 60)
        assert review and "+Falta validar la entrada" in review[0]["message"], \
            fail(f"al invitarlo, retoma el pedido solo: {review}")
        time.sleep(3)
        assert len(wa.sent_to(GROUP, mark)) == 1, "lo retoma una sola vez"
        assert list(github.invitations.values()) == ["otro/ajeno"], "no acepta una invitación que nadie pidió"

        whole = text_of(say(GROUP, MARTA, f"@anton lee el archivo docs/AUDITORIA.md de {pull}", "Marta", group=True))
        assert "Leí 2 página(s)" in whole and "Hallazgo 1499" in whole and "Fin." in whole, \
            fail(f"el archivo entero del PR, por páginas: {whole[:300]}")
        branch = text_of(say(GROUP, MARTA, "@anton lee https://github.com/grupo/Secreto/blob/feat/audit/docs/AUDITORIA.md",
                             "Marta", group=True))
        assert "de la rama" in branch, fail(f"una rama con «/» en el nombre: {branch}")
        listing = text_of(say(GROUP, MARTA, "@anton qué hay del repo grupo/secreto", "Marta", group=True))
        assert "PR #7 «Auditoría»" in listing and "README.md" in listing, fail(f"el resumen del repo: {listing}")
        mine = text_of(say(GROUP, LEO, "@anton cuál es tu cuenta de github", "Leo", group=True))
        assert "@anton-bot" in mine and "grupo/Secreto" in mine, fail(f"su cuenta y los repos de este grupo: {mine}")
        theirs = text_of(say(PASEO, CAMILA, "@anton cuál es tu cuenta de github", "Camila", group=True))
        assert "@anton-bot" in theirs and "Secreto" not in theirs, fail(f"no nombra los repos de otro grupo: {theirs}")
        escape = text_of(say(GROUP, MARTA, "@anton lee https://github.com/grupo/Secreto/blob/main/../../otro/ajeno",
                             "Marta", group=True))
        assert "no es de un archivo del repo" in escape, fail(f"una ruta no sale del repo: {escape}")

        other = text_of(say(PASEO, CAMILA, f"@anton revisa {pull}", "Camila", group=True))
        assert "no puedo entrar" in other and "Falta validar" not in other, \
            fail(f"un repo privado de un grupo no se lee desde otro: {other}")
        shared = text_of(say(PASEO, LEO, f"@anton revisa {pull}", "Leo", group=True))
        assert "+Falta validar la entrada" in shared, fail(f"alguien del grupo que lo tiene lo abre en otro: {shared}")
        private = text_of(say(MARTA, MARTA, f"revisa {pull}", "Marta"))
        assert "+Falta validar la entrada" in private, fail(f"alguien del grupo lo lee en privado: {private}")
        stranger = text_of(say(MATEO, MATEO, f"revisa {pull}", "Mateo"))
        assert "no puedo entrar" in stranger, fail(f"quien no está en un grupo que lo tiene no lo lee: {stranger}")

        github.repos["otro/ajeno"]["joined"] = True
        github.invitations.clear()
        by_hand = text_of(say(GROUP, LEO, "@anton mira https://github.com/otro/ajeno", "Leo", group=True))
        assert "no puedo entrar" in by_hand, fail(f"una invitación aceptada a mano no abre el repo: {by_hand}")
        captain = text_of(say(CAPTAIN, CAPTAIN, "mira https://github.com/otro/ajeno", "Capi"))
        assert "README.md" in captain, fail(f"el capitán sí entra: {captain}")
        github.repo("equipo/App", {"main": {"README.md": "La app"}}, pulls={
            3: {"title": "Pagos", "merged_at": "2026-12-19T10:00:00Z"}, 4: {"title": "Descartado"}})
        github.repos["equipo/app"]["joined"] = True
        refused = text_of(say(GROUP, LEO, "@anton mira https://github.com/equipo/App", "Leo", group=True))
        assert "no puedo entrar" in refused and "el capitán" in refused and "@anton-bot" in refused, \
            fail(f"dice las dos formas de abrirlo: {refused}")
        admin, mark = f"http://127.0.0.1:{w.port}/admin/github", len(wa.sent)
        assert _http("POST", admin, {"organization": "equipo", "groups": [wa.subjects[GROUP]]}, key="otra")[0] == 404
        assert _http("POST", admin, {"organization": "nadie", "groups": []}, key=ADMIN_KEY)[0] == 400
        code, opened = _http("POST", admin, {"organization": "Equipo", "groups": [wa.subjects[GROUP]]}, key=ADMIN_KEY)
        assert code == 200 and opened == {"organization": "equipo", "repos": ["equipo/App"]}, opened
        retaken = wa.wait_for(lambda b: b.sent_to(GROUP, mark), 60)
        assert retaken and "PR #3 «Pagos», de angel, 2026-12-19" in retaken[0]["message"], \
            fail(f"al abrir la organización, retoma lo que pidieron: {retaken}")
        assert "Descartado" not in retaken[0]["message"].split("fusionados:")[1], "un PR cerrado sin fusionar no cuenta"
        asked = len(w.llm.requests)
        known = text_of(say(GROUP, MARTA, "@anton cuál es tu cuenta de github", "Marta", group=True))
        assert "equipo/App" in known, fail(f"sabe qué repos hay sin que le den el enlace: {known}")
        assert any("aquí ya lees todos los repos de equipo" in json.dumps(r["messages"], ensure_ascii=False)
                   for r in w.llm.requests[asked:]), "cada turno le dice lo que ya puede leer"
        typo = text_of(say(GROUP, MARTA, "@anton mira https://github.com/equipo/Ap", "Marta", group=True))
        assert "Los que hay: equipo/App" in typo, fail(f"un repo mal escrito: dice cuáles hay: {typo}")
        apart = text_of(say(PASEO, CAMILA, "@anton mira https://github.com/equipo/App", "Camila", group=True))
        assert "no puedo entrar" in apart, fail(f"la organización no se abre en otro grupo: {apart}")
        hub = _http("GET", f"http://127.0.0.1:{w.port}/admin/status", key=ADMIN_KEY)[1]["github"]
        assert hub["organizations"] == {"equipo": [wa.subjects[GROUP]]}, hub
        assert _http("POST", admin, {"organization": "equipo", "groups": []}, key=ADMIN_KEY)[0] == 200
        shut = text_of(say(GROUP, MARTA, "@anton mira https://github.com/equipo/App", "Marta", group=True))
        assert "no puedo entrar" in shut, fail(f"sin grupos en la lista, se cierra: {shut}")
        assert {m for m, _ in github.calls} == {"GET", "PATCH"} and [
            p.rsplit("/", 1)[0] for m, p in github.calls if m == "PATCH"] == ["/user/repository_invitations"], \
            "solo lee: lo único que cambia es aceptar una invitación"
        hub = _http("GET", f"http://127.0.0.1:{w.port}/admin/status", key=ADMIN_KEY)[1]["github"]
        assert hub["account"] == "anton-bot" and set(hub["repos"]) == {"grupo/Secreto"}, hub


def test_limits(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail = w.wa, w.say, w.fail
        join(w)
        say(CAPTAIN, CAPTAIN, "hola", "Capi")

        usage, now = f"http://127.0.0.1:{w.port}/admin/usage", datetime.now(TZ)

        def limit(agent: str, name: str, used: float, hours: float, read: float = 0) -> dict:
            return {"agent": agent, "name": name, "used": used, "resets_at": (now + timedelta(hours=hours)).isoformat(),
                    "read_at": (now - timedelta(hours=read)).isoformat()}
        week = [limit("Claude", "Weekly", 0.23, 60), limit("Claude", "Fable Weekly", 0.05, 60),
                limit("Codex", "Weekly", 0.9, 66), limit("Antigravity", "Weekly", 0.5, 150)]
        assert _http("POST", usage, {"limits": week})[0] == 404
        status, bad = _http("POST", usage, {"limits": [{"agent": "Claude", "used": 2}]}, key=ADMIN_KEY)
        assert status == 400 and "límite incompleto" in bad["error"], bad
        mark = len(wa.sent)
        status, saved = _http("POST", usage, {"limits": week}, key=ADMIN_KEY)
        assert status == 200 and len(saved["limites"]) == 4, saved
        ring = wa.wait_for(lambda b: b.sent_to(CAPTAIN, mark), 30)
        assert ring and "Claude, Weekly: le queda 77%" in ring[0]["message"] and "Fable Weekly: le queda 95%" in \
            ring[0]["message"] and "Codex" not in ring[0]["message"] and "Antigravity" not in ring[0]["message"], \
            fail(f"a 3 días solo avisa lo que tiene de sobra: {ring}")
        older = _http("POST", usage, {"limits": [limit("Claude", "Weekly", 0.6, 60, read=1)]}, key=ADMIN_KEY)[1]
        assert next(q for q in older["limites"] if q["name"] == "Weekly" and q["agent"] == "Claude")["left"] == 0.77, \
            f"un dato más viejo no pisa al nuevo: {older}"
        time.sleep(3)
        assert len(wa.sent_to(CAPTAIN, mark)) == 1, "un aviso por límite y por día"
        shift = w.home / "anton" / "clock-shift"
        for hours, says, quiet in ((13, ["Claude, Weekly"], ["Codex"]), (43, ["Claude, Weekly", "Codex, Weekly: le "
                                                                              "queda 10%"], ["Antigravity"])):
            mark = len(wa.sent)
            _move_clock(w.home, hours * 3600)
            ring = wa.wait_for(lambda b: b.sent_to(CAPTAIN, mark), 30)
            assert ring and all(s in ring[0]["message"] for s in says) and not any(
                q in ring[0]["message"] for q in quiet), fail(f"aviso con el reloj {hours} h adelante: {ring}")
            time.sleep(3)
            assert len(wa.sent_to(CAPTAIN, mark)) == 1, f"un solo aviso con el reloj {hours} h adelante"
        shift.unlink()
        fresh = _http("POST", usage, {"limits": [limit("Claude", "Weekly", 0.0, 7 * 24)]}, key=ADMIN_KEY)[1]
        assert next(q for q in fresh["limites"] if q["name"] == "Weekly" and q["agent"] == "Claude")[
            "warned_days_before"] is None, f"una semana nueva empieza sin avisos: {fresh}"
        assert not any(q["name"] == "Fable Weekly" for q in fresh["limites"]), f"lo que ya no llega se borra: {fresh}"
        assert len(_http("GET", f"http://127.0.0.1:{w.port}/admin/status", key=ADMIN_KEY)[1]["quotas"]) == 3


def test_pairing(tmp_path):
    """A half-made session from a code that expired is not a link: asking again gives a new code right away, with no
    restart, and the code typed on the phone links the number and turns WhatsApp on."""
    with world(tmp_path, linked=False) as w:
        status = f"http://127.0.0.1:{w.port}/admin/status"
        pair = f"http://127.0.0.1:{w.port}/admin/pair"
        assert _http("GET", status, key=ADMIN_KEY)[1]["paired"] is False
        assert "falta «number»" in _http("POST", pair, {}, key=ADMIN_KEY)[1]["error"]

        expired = _http("POST", pair, {"number": "+593 97 000 0077"}, key=ADMIN_KEY)[1]
        fresh = _http("POST", pair, {"number": "+593 97 000 0077"}, key=ADMIN_KEY)[1]
        assert re.fullmatch(r"[0-9A-Z]{4}-[0-9A-Z]{4}", expired["code"] or ""), w.fail(f"primer código: {expired}")
        assert re.fullmatch(r"[0-9A-Z]{4}-[0-9A-Z]{4}", fresh["code"] or "") and fresh["code"] != expired["code"] \
            and "restarting" not in fresh, w.fail(f"un código caducado se reemplaza sin reiniciar: {fresh}")
        assert _http("GET", status, key=ADMIN_KEY)[1]["paired"] is False

        session = w.home / "platforms" / "whatsapp" / "session"
        (session / "typed-on-phone").write_text(fresh["code"].replace("-", ""))
        config = w.home / "config.yaml"
        assert w.wa.wait_for(lambda b: yaml.safe_load(config.read_text())["whatsapp"]["enabled"] is True, 30), \
            w.fail("vincular enciende WhatsApp")
        assert json.loads((session / "creds.json").read_text())["me"]["id"].startswith("593970000077")


def _threads(pid: int) -> list[str]:
    try:
        return [(task / "comm").read_text().strip() for task in Path(f"/proc/{pid}/task").iterdir()]
    except OSError:
        return []


def _running(session: int) -> dict[int, str]:
    found = {}
    for folder in Path("/proc").glob("[0-9]*"):
        with contextlib.suppress(OSError):
            if os.getsid(int(folder.name)) == session and (command := (folder / "cmdline").read_bytes()):
                found[int(folder.name)] = command.replace(b"\0", b" ").decode(errors="replace")
    return found


def _reload_plugins(home: Path) -> dict:
    pointer = home / "gateway.sock.path"
    with socket.socket(socket.AF_UNIX) as gateway:
        gateway.settimeout(120)
        gateway.connect(pointer.read_text().strip() if pointer.exists() else str(home / "gateway.sock"))
        gateway.sendall(json.dumps({"verb": "reload-plugins", "id": 1, "protocol": 1,
                                    "params": {"home": str(home)}}).encode() + b"\n")
        return json.loads(gateway.makefile().readline())["result"]


def test_nothing_piles_up(tmp_path):
    with world(tmp_path, linked=False) as w:
        gateway = w.wa.wait_for(
            lambda b: next((pid for pid in _running(w.proc.pid) if "anton-loop" in _threads(pid)), None), 30)
        assert gateway, w.fail("el reloj de Anton no arrancó")

        def clocks() -> list[str]:
            return sorted(name for name in _threads(gateway) if name in ("anton-loop", "anton-agents", "anton-x"))
        assert clocks() == ["anton-agents", "anton-loop", "anton-x"]
        assert w.wa.wait_for(lambda b: list(w.home.glob("gateway.sock*")), 60), w.fail("el gateway no abrió su control")
        for _ in range(2):
            assert "anton" in _reload_plugins(w.home)["plugins"], w.fail("el gateway no volvió a cargar el plugin")
        assert w.wa.wait_for(lambda b: clocks() == ["anton-agents", "anton-loop", "anton-x"], 30), \
            w.fail(f"volver a cargar el plugin deja un solo juego de relojes: {clocks()}")

        silent, half = (socket.create_connection(("127.0.0.1", w.port), timeout=30) for _ in range(2))
        with silent, half:
            half.sendall(b"POST /g/api/save/aaaaaaaaaaaa HTTP/1.1\r\nHost: anton\r\nContent-Length: 100\r\n\r\n{")
            assert silent.recv(1) == half.recv(1) == b"", "una conexión que no termina su pedido no retiene un hilo"

        code = _http("POST", f"http://127.0.0.1:{w.port}/admin/pair", {"number": "593970000077"}, key=ADMIN_KEY)[1]
        assert code["code"], w.fail(f"código para vincular: {code}")
        pairing = next(pid for pid, command in _running(w.proc.pid).items() if "pair.mjs" in command)
        os.kill(gateway, signal.SIGKILL)
        assert w.wa.wait_for(lambda b: pairing not in _running(w.proc.pid), 30), \
            "si el gateway muere, el proceso que espera el código no queda huérfano"


def _post(w, name: str, body: dict, cookie: str = "") -> tuple[int, dict, str]:
    req = urllib.request.Request(f"http://127.0.0.1:{w.port}/g/api/finance/{name}", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Cookie": cookie})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read()), (resp.headers["Set-Cookie"] or "").split(";")[0]
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read()), ""


class Bank:
    def __init__(self, w, box, folder: Path):
        self.w, self.box, self.shift = w, box, 0
        self.program, self.mailbox, self.google = (folder / name for name in ("program.js", "mailbox.json", "google.json"))

    def paste(self, state: dict) -> None:
        source = urllib.request.urlopen(f"http://127.0.0.1:{self.w.port}/g/gmail.js", timeout=20).read().decode()
        self.program.write_text(source.replace("__SERVER__", state["url"]).replace("__KEY__", state["key"])
                                .replace("__SENDERS__", ""))

    def run_google(self, entry: str = "forwardBankNotices") -> tuple[str, dict]:
        self.mailbox.write_text(json.dumps(self.box.mails))
        done = subprocess.run(["node", str(REPO / "tests" / "e2e" / "fake_gmail.mjs"), str(self.program), str(self.mailbox),
                               str(self.google), f"http://127.0.0.1:{self.w.port}", entry], capture_output=True, text=True,
                              timeout=60)
        assert done.returncode == 0, done.stderr
        return done.stdout, json.loads(self.google.read_text())

    def told(self, mark: int, words: str, timeout: float = 30) -> dict:
        hit = self.w.wa.wait_for(lambda b: [m for m in b.sent_to(FINANCE, mark) if words in m["message"]], timeout)
        assert hit, self.w.fail(f"esperaba «{words}»: {self.w.wa.sent_to(FINANCE, mark)}")
        return hit[0]

    def connect(self) -> None:
        self.w.wa.admins[FINANCE], self.w.wa.subjects[FINANCE] = {LEO}, "Finanzas"
        self.w.wa.event(FINANCE, LEO, "anton_added", "[anton added]")
        button = self.told(0, "Aquí llevo tus cuentas", 60)
        self.paste(_post(self.w, "connect", {"ticket": button["url"].split("=", 1)[1], "key": True})[1])
        self.run_google("connect")

    def after(self, minutes: float = 20) -> datetime:
        self.shift += minutes
        _move_clock(self.w.home, self.shift * 60)
        return datetime.now(TZ) + timedelta(minutes=self.shift)

    def written(self, mark: int) -> list[dict]:
        return self.w.wa.sent_to(FINANCE, mark, ("send", "send-url-button", "send-poll"))

    def finance(self, *calls: dict) -> str:
        return text_of(self.w.say(FINANCE, LEO, f"cuentas {json.dumps(calls)}", "Leo", group=True))

    def asks(self, mark: int, words: str) -> dict:
        hit = self.w.wa.wait_for(lambda b: [m for m in b.polls_to(FINANCE, mark) if words in m["question"]], 30)
        assert hit, self.w.fail(f"esperaba la encuesta «{words}»: {self.written(mark)}")
        return hit[0]

    def tap(self, poll: dict, option: str, words: str) -> dict:
        assert option in poll["options"], poll
        mark = len(self.w.wa.sent)
        self.w.wa.vote(FINANCE, LEO, poll["messageId"], option)
        return self.told(mark, words)


def test_finance(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail = w.wa, w.say, w.fail
        now = datetime.now(TZ)
        box = three_months(now)
        secret = box.add(now - timedelta(days=9), "Compra en línea", "Tu código de seguridad para la compra por $45.00 es:",
                         "482913")
        alone = box.add(now - timedelta(days=9), "Ingreso a tu banca", "Código de seguridad", "482914")
        box.other_layouts(now - timedelta(days=6))
        box.card(now - timedelta(days=5), "COMERCIAL PRUEBA GYE", 12.3)
        box.card(now - timedelta(days=5, hours=2), "ZX9 VENTAS", 3.1)
        for days, concept in ((5, "pago"), (12, "almuerzo"), (20, "almuerzo")):
            box.sent(now - timedelta(days=days), "MORA VERA LUIS ALBERTO", 3.25, concept)
        box.sent(now - timedelta(days=3), "SOTO LEON MARIA JOSE", 21, "pago")
        for days, parts in ((80, (150,)), (45, (150,)), (10, (100, 50))):
            arrived = now - timedelta(days=days)
            box.income(arrived, "FONDO DE PRUEBA UNO", 150, "aporte")
            for n, part in enumerate(parts):
                box.sent(arrived + timedelta(hours=2, minutes=n), ("RIOS PAZ ELENA RUTH", "ELENA RUTH RIOS PAZ")[n], part, "pago")
        box.sent(now - timedelta(days=9), "ELENA RUTH RIOS PAZ", 17, "pago")
        box.add(now - timedelta(days=8), "Aviso", "Movimiento registrado", "Transferencia", "Importe final 45.20 dolares",
                "ZUTANO")
        fake = box.add(now - timedelta(days=7), "Aviso de consumo", "Establecimiento: ESTAFA", "Valor: USD 900.00",
                       sender="pichincha.com <avisos@pichincha-seguro.com>")
        desk = Bank(w, box, tmp_path)
        run_google, told = desk.run_google, desk.told

        def ticket(button: dict, kind: str) -> str:
            assert button["path"] == "send-url-button" and button["url"].startswith(f"{PUBLIC}/g/finance.html#{kind}="), button
            return button["url"].split("=", 1)[1]

        join(w)
        crowded = text_of(say(GROUP, LEO, "@anton lleva mis finanzas", "Leo", group=True))
        assert "hay más gente" in crowded, fail(f"en un grupo con más gente no empieza: {crowded}")

        wa.admins[FINANCE], wa.subjects[FINANCE] = {LEO}, "Finanzas"
        wa.event(FINANCE, LEO, "anton_added", "[anton added]")
        hello = told(0, "Aquí llevo tus cuentas", 60)
        connect = {"ticket": ticket(hello, "connect")}
        state = _post(w, "connect", {**connect, "key": True})[1]
        assert state["url"] == f"{PUBLIC}/g/api/finance/mail" and not state["arrived"], state
        desk.paste(state)

        mark = len(wa.sent)
        output, script = run_google("connect")
        assert "Conectado" in output and script["triggers"] == [{"name": "forwardBankNotices", "minutes": 5}], output
        assert not {secret, alone, fake} & set(script["posts"]), "un código o un banco falso no salen de Gmail"
        intro = told(mark, "en los avisos de tu banco")
        assert "De este sueldo te sobrarán" in intro["message"] and intro["buttonText"] == "Ver mis gastos", intro
        assert re.search(r"En \w+ (?:llevas gastados|gastaste) \*\$\d+", intro["message"]), intro
        assert _post(w, "connect", connect)[1]["synced"], "la página de conexión ve que terminó"
        stored = w.db.read_bytes()
        assert b"Estimado cliente" not in stored and b"482913" not in stored and b"ZUTANO" not in stored, \
            "del correo solo quedan monto, comercio y fecha"

        opened = {"ticket": ticket(intro, "page")}
        status, page, cookie = _post(w, "open", opened)
        assert status == 200 and page["tab"] == "summary" and cookie, page
        assert _post(w, "open", opened)[0] == 403 and _post(w, "page", {})[0] == 403, "un enlace abre un solo teléfono"
        assert [f["label"] for f in page["fixed"]] == ["Netflix", "Claro"] and page["payday"]["days"] == [15, 31], page["fixed"]
        assert [(s["people"], s["paid"][0]["name"]) for s in page["splits"]] == [(3, "Ana")], page["splits"]
        assert "XXXXXX" in page["unread"][0]["shape"] and page["skipped"] == 2, page["unread"]
        month = page["month"]
        assert month["line"][-1] == round(month["spent"], 2) and month["before"], month
        shown_until = now if now.day > 3 else now.replace(day=1) - timedelta(days=1)
        assert month["closed"] == (now.day < 4) and len(month["line"]) == shown_until.day, "los 3 primeros días muestra el mes que cerró"
        assert month["same_days"] <= month["before"][-1] + 0.01, month
        noted = {n["kind"]: n["text"] for n in page["noticed"]}
        assert "En efectivo se te van unos *$35*" in noted["cash"], noted
        assert {m["name"] for m in page["moves"] if m["person"]} == {
            "Ana Perez", "Luis Mora", "Maria Soto", "Elena Rios", "Fondo de Prueba Uno"}, "los nombres se leen como los dices"
        found = {m["label"]: (m["kind"], m["amount"]) for m in page["moves"]}
        assert found["Steam"] == ("spend", 11.5) and found["Movistar"] == ("spend", 5.35), found
        assert found["Banco de Prueba"] == ("spend", 20) and not {20, 5000} & {
            m["amount"] for m in page["moves"] if m["label"] != "Banco de Prueba"}, "una promoción no es un gasto"
        deadline = time.time() + 30
        while "Zx9 Ventas" not in w.llm.script.shops and time.time() < deadline:
            time.sleep(0.5)
        assert set(w.llm.script.shops) == {"Comercial Prueba", "Zx9 Ventas"}, f"el modelo solo ve comercios: {w.llm.script.shops}"
        time.sleep(1)
        page = _post(w, "page", {}, cookie)[1]
        sorted_as = {m["label"]: m["category"] for m in page["moves"]}
        assert sorted_as["Comercial Prueba"] == "Supermercado" and sorted_as["Mora Vera Luis Alberto"] == "Comida fuera", sorted_as
        assert [(u["name"], u["total"]) for u in page["unsorted"]] == [
            ("Maria Soto", 21), ("Elena Rios", 17), ("Zx9 Ventas", 3.1)], page["unsorted"]
        assert [(each["name"], each["to"], each["times"]) for each in page["passing"]] == [
            ("Fondo de Prueba Uno", "Elena Rios", 3)], page["passing"]
        assert [m["amount"] for m in page["moves"] if m["name"] == "Elena Rios" and m["spend"]] == [17], "lo que pasa no es gasto"
        label = page["passing"][0]["label"]
        page = _post(w, "mine", {"label": label, "mine": True}, cookie)[1]
        assert not page["passing"] and sum(m["spend"] for m in page["moves"] if m["name"] == "Elena Rios") == 5, page["passing"]
        page = _post(w, "mine", {"label": label, "mine": False}, cookie)[1]
        assert page["passing"][0]["to"] == "Elena Rios", page["passing"]
        page = _post(w, "rename", {"label": label, "name": "Fondo"}, cookie)[1]
        assert page["passing"][0]["name"] == "Fondo", page["passing"]
        page = _post(w, "balance", {"cash": 10}, cookie)[1]
        assert page["wallet"] == 10, page["wallet"]
        with sqlite3.connect(w.db) as conn:
            conn.execute("UPDATE finance_moves SET label = 'Otro Banco', person = 0 WHERE label LIKE '%Elena%'")
            stored = conn.execute("UPDATE finance_mails SET reader = 0").rowcount
        page = _post(w, "page", {}, cookie)[1]
        assert page["passing"][0]["to"] is None and "Otro Banco" in {m["label"] for m in page["moves"]}, page["passing"]
        mark = len(wa.sent)
        for _ in range(stored // 100 + 1):
            run_google()
        page = _post(w, "page", {}, cookie)[1]
        assert "Otro Banco" not in {m["label"] for m in page["moves"]}, "lo que leyó una versión anterior se lee de nuevo"
        assert [(each["to"], each["times"]) for each in page["passing"]] == [("Elena Rios", 3)], page["passing"]
        with sqlite3.connect(w.db) as conn:
            assert not conn.execute("SELECT COUNT(*) FROM finance_mails WHERE reader = 0").fetchone()[0], stored
        time.sleep(2)
        assert not wa.sent_to(FINANCE, mark), "leer de nuevo no manda avisos"
        split = page["splits"][0]
        assert split["missing"] == 1
        page = _post(w, "ignore", {"key": f"paid:{split['id']}"}, cookie)[1]
        assert page["splits"][0]["missing"] == 0 and page["splits"][0]["share"] == 10, page["splits"]
        page = _post(w, "balance", {"amount": 200}, cookie)[1]
        assert page["balance"] == 200 and page["forecast"]["from_balance"], page["forecast"]
        page = _post(w, "category", {"label": "KFC", "category": "Ocio"}, cookie)[1]
        assert {m["category"] for m in page["moves"] if m["label"] == "KFC"} == {"Ocio"}
        assert _post(w, "category", {"label": "KFC", "category": "Nada"}, cookie)[0] == 400
        page = _post(w, "ignore", {"key": "fixed:Netflix"}, cookie)[1]
        assert [f["label"] for f in page["fixed"]] == ["Claro"]
        page = _post(w, "restore", {"key": "fixed:Netflix"}, cookie)[1]
        assert len(page["fixed"]) == 2
        mark = len(wa.sent)
        assert _post(w, "renew", {**opened, "kind": "page"})[0] == 200
        told(mark, "enlace nuevo")

        _move_clock(w.home, 1800)
        later = datetime.now(TZ) + timedelta(minutes=30)
        mark = len(wa.sent)
        box.card(later - timedelta(minutes=9), "UBER *TRIP", 6.4)
        run_google()
        assert told(mark, "Uber")["message"] == "Pagaste *$6.40* en Uber.\nTe quedan *$193.60* en el banco."
        box.card(later - timedelta(minutes=7), "UBER *TRIP", 6.4)
        box.card(later - timedelta(minutes=5), "DE PRATI CENTRO", 180)
        run_google()
        assert told(mark, "De Prati")["message"] == "Pagaste *$180* en De Prati."
        double = wa.wait_for(lambda b: [m for m in b.polls_to(FINANCE, mark) if "¿Fue una sola compra?" in m["question"]], 30)
        assert double and double[0]["question"] == (
            "Uber te cobró 2 veces $6.40, con 2 minutos de diferencia. Te quedan $7.20 en el banco. ¿Fue una sola compra?"), double
        assert "por los $180 de De Prati" in told(mark, "de De Prati.")["message"]

        answer = text_of(say(FINANCE, LEO, "me alcanza para unos zapatos de $45?", "Leo", group=True))
        assert "Todavía no" in answer, fail(f"responde sin que lo mencionen: {answer}")
        assert "sobre todo en" in text_of(say(FINANCE, LEO, "en qué gasto?", "Leo", group=True))
        assert "Ana Perez te mandó *$10*" in text_of(say(FINANCE, LEO, "cuánto me mandó ana?", "Leo", group=True))
        blocked = text_of(say(FINANCE, LEO, "busca en el historial", "Leo", group=True))
        assert "solo usas `finance`" in blocked, fail(f"las otras herramientas no corren ahí: {blocked}")
        groups = text_of(say(LEO, LEO, "qué tengo", "Leo"))
        assert "Curso de prueba" in groups and "Finanzas" not in groups, fail(f"no sale del grupo: {groups}")

        sunday = (now + timedelta(days=3)).replace(hour=19, minute=5)
        sunday += timedelta(days=6 - sunday.weekday())
        mark = len(wa.sent)
        _move_clock(w.home, (sunday - now).total_seconds())
        assert "Conectar correos" == told(mark, "no recibo los avisos")["buttonText"]
        box.card(sunday - timedelta(days=1), "SUPERMAXI CENTRO", 60)
        run_google()
        week = told(mark, "esta semana")
        assert week["buttonText"] == "Abrir mis cuentas" and "Gastaste *$" in week["message"], week
        asked = wa.wait_for(lambda b: [m for m in b.polls_to(FINANCE, mark) if "30 días van" in m["question"]], 30)
        assert asked and "lo que le pasas a Maria Soto" in asked[0]["question"], fail(f"pregunta con una encuesta: {asked}")
        wa.vote(FINANCE, LEO, asked[0]["messageId"], "Casa")
        assert told(mark, "lo de Maria Soto va en Casa")["buttonText"] == "Ordenar el resto"
        assert {m["category"] for m in _post(w, "page", {}, cookie)[1]["moves"] if m["name"] == "Maria Soto"} == {"Casa"}

        wa.admins[FINANCE].add(MARTA)
        mark = len(wa.sent)
        for minutes in (6, 4):
            box.card(sunday - timedelta(minutes=minutes), "KFC URDESA", 9.9)
        run_google()
        told(mark, "Hay alguien más en el grupo")
        assert "9.90" not in text_of(wa.sent_to(FINANCE, mark)), "con alguien más en el grupo no habla de plata"
        wa.admins[FINANCE].discard(MARTA)

        first = (sunday.replace(day=28) + timedelta(days=5)).replace(day=1, hour=9, minute=5)
        mark = len(wa.sent)
        box.card(first - timedelta(days=1), "SUPERMAXI CENTRO", 20)
        _move_clock(w.home, (first - now).total_seconds())
        run_google()
        assert "Donde más gastaste fue" in told(mark, "gastaste *$")["message"], "el día 1 cierra el mes"

        assert "Borré tus movimientos" in text_of(say(FINANCE, LEO, "borra mis finanzas", "Leo", group=True))
        with sqlite3.connect(w.db) as conn:
            left = [conn.execute(f"SELECT COUNT(*) FROM {t} WHERE chat = ?", (FINANCE,)).fetchone()[0]
                    for t in ("finance", "finance_keys", "finance_mails", "finance_moves", "finance_notes")]
        assert left == [0] * 5 and _post(w, "page", {}, cookie)[0] == 403, left
        output, script = run_google()
        assert "se apagó" in output and script["triggers"] == [], output


def test_finance_notices(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail = w.wa, w.say, w.fail
        now = datetime.now(TZ)
        box = Mailbox(now)
        for days in (60, 45, 30, 15):
            box.income(now - timedelta(days=days, hours=3), "EMPRESA DE PRUEBA S.A.", 400, "ROL DE PAGOS")
        for days in range(1, 58, 3):
            box.card(now - timedelta(days=days, hours=2), ("KFC URDESA", "UBER *TRIP", "FYBECA CENTRO")[days % 3], 6 + days % 5)
        for days in (50, 35, 20):
            box.income(now - timedelta(days=days), "FONDO DE PRUEBA UNO", 150, "aporte")
            box.sent(now - timedelta(days=days) + timedelta(hours=2), "RIOS PAZ ELENA RUTH", 150, "pago")
            box.income(now - timedelta(days=days + 3), "PEREZ SOLIS ANA LUCIA", 40, "regalo")
        box.sent(now - timedelta(hours=5), "SOTO LEON MARIA JOSE", 21, "pago")
        bank = Bank(w, box, tmp_path)
        after = bank.after

        notices: list[str] = []

        def news(*expected: str) -> list[dict]:
            mark = len(wa.sent)
            bank.run_google()

            def sent(_) -> list[dict]:
                return [m for m in bank.written(mark) if m["path"] != "send-poll" or "¿En qué fue?" in m["question"]]
            assert wa.wait_for(lambda b: len(sent(b)) >= len(expected), 30), fail(f"esperaba {expected}: {sent(wa)}")
            time.sleep(0 if expected else 3)
            got = [m.get("question") or m["message"] for m in sent(wa)]
            assert got == list(expected), fail(f"esperaba {expected}: {got}")
            notices.extend(expected)
            return sent(wa)

        def own(at: datetime, way: str, amount: float) -> None:
            box.add(at, f"Transferencia {way}", "Estimado LEO DAVID PAZ MORA", *(
                ("Ordenante: PAZ MORA LEO DAVID",) if way == "recibida" else ("Beneficiario: PAZ MORA LEO DAVID",)),
                f"Monto: ${amount:.2f}", f"Fecha: {at:%d/%m/%Y %H:%M}")

        join(w)
        bank.connect()
        assert "Te escribo con cada movimiento" in bank.told(0, "en los avisos de tu banco")["message"]
        bank.told(0, "¿Cuánto tienes ahora en el banco?")
        assert not wa.polls_to(FINANCE), "lo de antes de conectar no llega de golpe"

        box.income(after(), "PEREZ SOLIS ANA LUCIA", 50, "regalo")
        news("Te llegaron *$50* de Ana Perez.")
        answer = text_of(say(FINANCE, LEO, "en el banco hay 200", "Leo", group=True))
        assert "tienes *$200* en el banco" in answer and "Si un día no cuadra" in answer, fail(answer)

        box.card(after(), "KFC URDESA", 6.5)
        news("Pagaste *$6.50* en KFC.\nTe quedan *$193.50* en el banco.")
        news()
        at = after()
        box.income(at - timedelta(minutes=2), "PEREZ SOLIS ANA LUCIA", 50, "regalo")
        box.card(at, "SWEET AND COFFEE", 3.5)
        news("Te llegaron *$50* de Ana Perez.\nPagaste *$3.50* en Sweet & Coffee.\nAhora tienes *$240* en el banco.")

        box.sent(after(), "VEGA RUIZ TOMAS JOSE", 12, "pago")
        poll = news("Le pasaste $12 a Tomas Vega. Te quedan $228 en el banco. ¿En qué fue?")[0]
        mark = len(wa.sent)
        wa.vote(FINANCE, LEO, poll["messageId"], "Comida fuera")
        bank.told(mark, "Listo, lo de Tomas Vega va en Comida fuera.")
        box.sent(after(), "VEGA RUIZ TOMAS JOSE", 8, "pago")
        news("Le pasaste *$8* a Tomas Vega.\nTe quedan *$220* en el banco.")
        at = after()
        box.card(at - timedelta(minutes=1), "FYBECA CENTRO", 5)
        box.card(at, "ZX9 VENTAS", 10)
        news("Pagaste *$5* en Fybeca.", "Pagaste $10 en Zx9 Ventas. Te quedan $205 en el banco. ¿En qué fue?")
        at = after()
        box.add(at, "Aviso de consumo", "Se realizó un consumo con tu tarjeta de débito.", "Valor: USD 5.00",
                f"Fecha: {at:%d/%m/%Y %H:%M}")
        news("Compra con tarjeta de $5: el aviso no dice en qué. No lo cuento hasta que me digas. ¿En qué fue?")
        answer = text_of(say(FINANCE, LEO, "eso fue un almuerzo", "Leo", group=True))
        assert "Listo, ese pago de $5 va en Comida fuera." in answer, fail(answer)

        at = after()
        box.add(at, "Depósito recibido", "Se realizó un depósito en tu cuenta.", "Monto: $30.00", f"Fecha: {at:%d/%m/%Y %H:%M}")
        news("Entró un depósito de *$30*.\nAhora tienes *$230* en el banco.")
        box.income(at, "PEREZ SOLIS ANA LUCIA", 30, "regalo")
        news()
        box.income(after(), "FONDO DE PRUEBA UNO", 150, "aporte")
        news("Te llegaron *$150* de Fondo de Prueba Uno, para Elena Rios.\nAhora tienes *$380* en el banco.")
        box.sent(after(), "RIOS PAZ ELENA RUTH", 150, "pago")
        news("Le pasaste *$150* a Elena Rios.\nTe quedan *$230* en el banco.")
        own(after(), "recibida", 40)
        news("Te llegaron *$40* desde otra cuenta tuya.\nAhora tienes *$270* en el banco.")
        at = after()
        own(at, "enviada", 25)
        own(at, "recibida", 25)
        news("Pasaste *$25* entre tus cuentas.\nSigues con *$270* en el banco.")

        box.income(after(), "EMPRESA DE PRUEBA S.A.", 400, "ROL DE PAGOS")
        mark = len(wa.sent)
        bank.run_google()
        assert bank.told(mark, "Cayó tu sueldo")["message"] == "Cayó tu sueldo: *$400*.\nAhora tienes *$670* en el banco."
        assert re.match(r"Llegas al sueldo del \d+ con unos \$\d+\. ¿Apartamos una parte\?", bank.asks(mark, "Apartamos")["question"])

        box.card(after(), "DE PRATI CENTRO", 700)
        mark = len(wa.sent)
        bank.run_google()
        assert re.fullmatch(r"Pagaste \*\$700\* en De Prati\.\nTu saldo ya no me cuadra\. Lo más grande que salió fue \*\$700\* de De Prati, "
                            r"el \d+ \w+\.\nSi está mal, dime «bórralo»\. Si está bien, ¿cuánto tienes ahora en el banco\?",
                            bank.told(mark, "De Prati")["message"])
        assert "tienes *$90* en el banco" in text_of(say(FINANCE, LEO, "en el banco hay 90", "Leo", group=True))
        assert "Tienes *$90* en el banco" in text_of(say(FINANCE, LEO, "cuánto tengo?", "Leo", group=True))
        assert len([m for m in wa.sent_to(FINANCE) if "¿Cuánto tienes ahora en el banco?" in m["message"]]) == 1, \
            "el saldo se pide una vez"
        everything = [m.get("question") or m["message"] for m in bank.written(0)]
        assert [everything.count(each) for each in notices] == [1] * len(notices), "cada movimiento se cuenta una sola vez"


def test_finance_doubts(tmp_path):
    with world(tmp_path) as w:
        wa, fail = w.wa, w.fail
        now = datetime.now(TZ)
        box = Mailbox(now)
        for days in range(1, 40, 3):
            box.card(now - timedelta(days=days, hours=2), ("KFC URDESA", "UBER *TRIP", "FYBECA CENTRO")[days % 5 % 3], 6 + days % 5)
        raffles = [
            box.add(now - timedelta(days=2), "Tus compras tienen recompensa", "Participa en el sorteo de $30,000 por cada consumo "
                    "con tu tarjeta.", f"Fecha: {now:%d/%m/%Y}"),
            box.add(now - timedelta(days=2), "Novedades de tu tarjeta", "Por tus compras puedes ser el ganador.", "$30,000",
                    f"Fecha: {now:%d/%m/%Y}", "Tarjeta: 1234"),
            box.add(now - timedelta(days=2), "Novedades de tu tarjeta", "Has realizado 3 consumos este mes. Un premio te espera.",
                    "$30,000", f"Fecha: {now:%d/%m/%Y}"),
            box.add(now - timedelta(days=2), "Campaña de beneficios", "Se realizó un consumo.", "Valor: USD 30,000.00")]
        bank = Bank(w, box, tmp_path)
        after = bank.after

        def page() -> dict:
            return _post(w, "page", {}, cookie)[1]

        def news() -> int:
            mark = len(wa.sent)
            bank.run_google()
            return mark

        join(w)
        bank.connect()
        intro = bank.told(0, "en los avisos de tu banco")
        cookie = _post(w, "open", {"ticket": intro["url"].split("=", 1)[1]})[2]
        assert max(m["amount"] for m in page()["moves"]) < 20 and not page()["held"], "un sorteo no es una compra"
        bank.told(0, "¿Cuánto tienes ahora en el banco?")
        assert "tienes *$200* en el banco" in bank.finance({"action": "balance", "amount": 200})

        at = after()
        box.add(at, "Aviso de consumo", "Se realizó un consumo con tu tarjeta. Participa en el sorteo de $30,000.",
                "Establecimiento: KFC URDESA", "Valor: USD 10.00", f"Fecha: {at:%d/%m/%Y %H:%M}")
        assert "Pagaste *$10* en KFC.\nTe quedan *$190*" in bank.told(news(), "KFC")["message"], "un consumo con publicidad sí cuenta"

        at = after()
        doubtful = box.add(at, "Aviso de consumo", "Se realizó un consumo.", "Establecimiento: UBER *TRIP", "Valor: USD 30.000",
                           f"Fecha: {at:%d/%m/%Y %H:%M}")
        poll = bank.asks(news(), "el monto del aviso puede ser $30 o $30,000")
        assert poll["options"] == ["$30", "$30,000", "No, bórralo"] and page()["balance"] == 190, poll
        assert [(m["id"], m["doubt"]) for m in page()["held"]] == [(doubtful, "amount")], page()["held"]
        assert "Te quedan *$160* en el banco" in bank.tap(poll, "$30", "ya cuento Uber")["message"]

        huge = box.card(after(), "ZX9 VENTAS", 30000)
        poll = bank.asks(news(), "Es mucho más de lo que sueles pagar")
        assert page()["balance"] == 160 and page()["month"]["spent"] < 1000, "lo desmedido espera respuesta"
        assert "Ya no cuenta" in bank.tap(poll, "No, bórralo", "borré Zx9 Ventas")["message"]
        unnamed = after()
        nameless = box.add(unnamed, "Aviso de consumo", "Se realizó un consumo con tu tarjeta de débito.", "Valor: USD 5.00",
                           f"Fecha: {unnamed:%d/%m/%Y %H:%M}")
        poll = bank.asks(news(), "No lo cuento hasta que me digas. ¿En qué fue?")
        assert page()["balance"] == 160 and page()["held"][0]["id"] == nameless, page()["held"]
        assert "Te quedan *$155*" in bank.tap(poll, "Transporte", "va en Transporte")["message"]

        before = page()
        with sqlite3.connect(w.db) as conn:
            conn.execute("UPDATE finance_mails SET reader = 3, asked = 3")
            conn.execute("INSERT INTO finance_moves VALUES (?, ?, ?, 'spend', 30000, 'Compra con tarjeta', 'Otros', 0, 0, 'purchase', "
                         "NULL, '', 1)", (FINANCE, raffles[0], datetime.now(TZ).isoformat()))
        assert page()["held"][0]["amount"] == 30000, page()["held"]
        mark = news()
        news()
        again = page()
        assert not again["held"] and again["balance"] == before["balance"] and again["month"]["spent"] == before["month"]["spent"], \
            (again["held"], again["balance"])
        assert [m["id"] for m in again["dismissed"]] == [huge], "lo borrado no vuelve al leer otra vez"
        time.sleep(2)
        assert not wa.sent_to(FINANCE, mark), "leer de nuevo no manda avisos"

        box.card(after(), "FYBECA CENTRO", 5)
        bank.told(news(), "Te quedan *$150*")
        said = bank.finance({"action": "delete_move", "what": "fybeca", "amount": 5})
        assert "borré Fybeca, *$5*" in said and "Te quedan *$155*" in said, fail(said)
        assert "está de vuelta" in bank.finance({"action": "restore_move"} | {"what": "fybeca"}) and page()["balance"] == 150
        kfc = next(m for m in page()["moves"] if m["label"] == "KFC" and m["amount"] == 10)
        spent = page()["month"]["spent"]
        gone = _post(w, "dismiss", {"id": kfc["id"]}, cookie)[1]
        assert gone["balance"] == 160 and kfc["id"] not in {m["id"] for m in gone["moves"]}, gone["balance"]
        assert gone["month"]["closed"] or round(spent - gone["month"]["spent"], 2) == 10, "el mes se recalcula"
        assert _post(w, "reinstate", {"id": kfc["id"]}, cookie)[1]["balance"] == 150
        assert _post(w, "dismiss", {"id": "otro"}, cookie)[0] == 400

        wrong = box.card(after(), "DE PRATI CENTRO", 900)
        off = bank.told(news(), "ya no me cuadra")["message"]
        assert "fue *$900* de De Prati" in off and "dime «bórralo»" in off, off
        for shop in ("KFC URDESA", "UBER *TRIP"):
            box.card(after(), shop, 7)
            assert "cuadra" not in bank.told(news(), "Pagaste *$7*")["message"], "lo dice una sola vez"
        said = bank.finance({"action": "delete_move"})
        assert "borré De Prati, *$900*" in said and "Te quedan *$136*" in said, fail(said)
        assert wrong in {m["id"] for m in page()["dismissed"]}


def test_finance_choices(tmp_path):
    with world(tmp_path) as w:
        wa, say, fail = w.wa, w.say, w.fail
        now = datetime.now(TZ)
        box = Mailbox(now)
        for days in range(1, 60, 2):
            box.card(now - timedelta(days=days, hours=2), ("KFC URDESA", "UBER *TRIP", "FYBECA CENTRO")[days % 3], 4 + days % 3)
        for days in (62, 32, 2):
            box.card(now - timedelta(days=days), "NETFLIX.COM", 9.19)
        for days, amount in ((6, 25), (5, 60), (4, 25)):
            box.sent(now - timedelta(days=days), "VEGA RUIZ TOMAS JOSE", amount, "pago")
        for days, amount in ((6, 120), (5, 15)):
            box.income(now - timedelta(days=days), "PEREZ SOLIS ANA LUCIA", amount, "pago")
        bank = Bank(w, box, tmp_path)

        def page() -> dict:
            return _post(w, "page", {}, cookie)[1]

        join(w)
        assert "solo en tu grupo de finanzas" in text_of(say(LEO, LEO, 'cuentas [{"action": "status"}]', "Leo")), \
            fail("por privado señala el grupo")
        bank.connect()
        intro = bank.told(0, "en los avisos de tu banco")
        cookie = _post(w, "open", {"ticket": intro["url"].split("=", 1)[1]})[2]
        bank.told(0, "¿Cuánto tienes ahora en el banco?")
        bank.finance({"action": "balance", "amount": 2000})

        payday = (now + timedelta(days=12)).replace(hour=0, minute=0, second=0, microsecond=0)
        said = bank.finance({"action": "payday", "date": f"{payday:%Y-%m-%d}"})
        assert f"tu próximo sueldo llega el {payday.day} de" in said and f"Llegas al sueldo del {payday.day}" in said, fail(said)
        shown = page()
        assert shown["payday"]["stated"] and datetime.fromisoformat(shown["payday"]["next"]) == payday, shown["payday"]
        assert shown["payday"]["days"] == [payday.day] and shown["forecast"]["days"] == 12, shown["forecast"]
        assert "días desde hoy" in bank.finance({"action": "payday", "date": "2020-01-24"})

        said = bank.finance({"action": "forecast"})
        figures = [float(re.findall(r"-?\$[\d,.]*\d", line)[-1].replace("$", "").replace(",", "")) for line in said.splitlines()
                   if line.startswith("•")]
        left = float(re.search(r"Te quedan \*\$([\d,.]*\d)\*", said)[1].replace(",", ""))
        assert len(figures) >= 2 and round(sum(figures), 2) == left == page()["forecast"]["leftover"], fail(said)

        assert "ya no te muestro el pronóstico" in bank.finance({"action": "hide_forecast"})
        said = bank.finance({"action": "status"})
        assert "Llegas" not in said and "gasta" in said and page()["hides_forecast"], fail(said)
        mark = len(wa.sent)
        box.income(bank.after(), "EMPRESA DE PRUEBA S.A.", 400, "ROL DE PAGOS")
        bank.run_google()
        assert "Llegas" not in bank.told(mark, "Cayó tu sueldo")["message"]
        time.sleep(3)
        assert "Apartamos" not in text_of(wa.polls_to(FINANCE, mark)) and not [
            m for m in bank.written(mark) if "Llegas" in (m.get("question") or m["message"])], "el pronóstico sigue oculto"
        assert "te muestro el pronóstico otra vez.\nLlegas al sueldo" in bank.finance({"action": "show_forecast"})
        assert not _post(w, "forecast", {"show": True}, cookie)[1]["hides_forecast"]
        assert "cada mes" not in bank.finance({"action": "payday", "days": [15, 30]}) and page()["payday"]["days"] == [15, 30]

        target = now + timedelta(days=18)
        mark = len(wa.sent)
        said = bank.finance({"action": "goal", "amount": 100, "date": f"{target:%Y-%m-%d}"}, {"action": "goal", "amount": 50},
                            {"action": "limit", "what": "comida", "amount": 80, "date": f"{target:%Y-%m-%d}"})
        assert said.startswith("Esto quedó:") and said.count("•") == 3 and f"llegas al {target.day} " in said, fail(said)
        assert "Apartamos *$100*" in said and "Apartamos *$50*" in said and "Tope de *$80* en comida" in said, fail(said)
        time.sleep(3)
        assert len(bank.written(mark)) == 1, "varios cambios en un mensaje tienen una sola respuesta"
        going = bank.finance({"action": "plans"})
        assert f"Apartar $100 hasta el {target.day} " in going and "Apartar $50, a este paso" in going, fail(going)

        said = bank.finance({"action": "category", "what": "tomas", "amount": 25, "category": "Comida fuera"})
        assert "Lo que le pasas a Tomas Vega de $25 va en Comida fuera" in said, fail(said)
        kinds = {(m["amount"], m["category"]) for m in page()["moves"] if m["name"] == "Tomas Vega"}
        assert kinds == {(25, "Comida fuera"), (60, "Transferencias")}, kinds
        said = bank.finance({"action": "not_mine", "what": "ana", "min": 100})
        assert "Lo que Ana Perez te manda desde $100 no cuenta como tuyo" in said, fail(said)
        passed = {m["amount"]: m["canceled"] for m in page()["moves"] if m["name"] == "Ana Perez"}
        assert passed == {120: True, 15: False}, passed
        said = bank.finance({"action": "not_mine", "what": "tomas", "amount": 60})
        assert {m["amount"]: m["spend"] for m in page()["moves"] if m["name"] == "Tomas Vega"} == {25: True, 60: False}, fail(said)
        rules = page()["rules"]
        assert len(rules) == 3 and len(_post(w, "unrule", {"rule": rules[0]["rule"]}, cookie)[1]["rules"]) == 2, rules
        assert "Borré esta regla" in bank.finance({"action": "forget_rule", "what": "ana"}) and len(page()["rules"]) == 1


def test_finance_ideas(tmp_path):
    with world(tmp_path) as w:
        wa, say = w.wa, w.say
        now = (datetime.now(TZ) + timedelta(days=1)).replace(hour=10, minute=0)
        box = Mailbox(now)
        for days in (68, 53, 38, 23, 8):
            box.income(now - timedelta(days=days, hours=3), "EMPRESA DE PRUEBA S.A.", 400, "ROL DE PAGOS")
        for days in (70, 40, 10):
            box.card(now - timedelta(days=days), "NETFLIX.COM", 9.19)
            box.card(now - timedelta(days=days, hours=1), "DISNEY PLUS", 7.99)
        for days in range(1, 74, 3):
            box.card(now - timedelta(days=days, hours=2), "KFC URDESA", 9)
        bank = Bank(w, box, tmp_path)
        after, asks, tap = bank.after, bank.asks, bank.tap

        def bring(words: str = "") -> int:
            mark = len(wa.sent)
            bank.run_google()
            if words:
                bank.told(mark, words)
            return mark

        def speak(text: str) -> int:
            mark = len(wa.sent)
            wa.say(FINANCE, LEO, text, name="Leo", group=True)
            return mark

        join(w)
        after((now - datetime.now(TZ)) / timedelta(minutes=1))
        bank.connect()
        bank.told(0, "¿Cuánto tienes ahora en el banco?")
        assert not wa.polls_to(FINANCE), "una propuesta espera a que conteste el saldo"
        mark = len(wa.sent)
        say(FINANCE, LEO, "en el banco hay 200", "Leo", group=True)
        saving = asks(mark, "¿Apartamos una parte?")
        mark = len(wa.sent)
        apart = saving["options"][0]
        assert re.fullmatch(r"Apartar \$\d+: hasta \$\d+ al día", apart), saving
        amount = int(re.search(r"\d+", apart)[0])
        assert f"apartamos *${amount}*" in tap(saving, apart, "Listo")["message"]
        box.card(after(), "FYBECA CENTRO", 5)
        bring("Pagaste *$5* en Fybeca")
        time.sleep(5)
        assert not wa.polls_to(FINANCE, mark), "una propuesta al día, también si ya contestó"
        after(24 * 60)
        bank.run_google()
        habit = asks(mark, "Pagaste 10 veces en KFC en 30 días: $90. Con 5 te quedan $45 al mes, $540 al año.")
        mark = len(wa.sent)
        assert "tope de *5 veces* en KFC" in tap(habit, "Hasta 5 veces en 30 días", "Listo")["message"]
        time.sleep(5)
        assert not wa.polls_to(FINANCE, mark), "la siguiente es de otro día"
        paid = asks(speak("qué me propones"), "Pagas 2 suscripciones: $17.18 al mes, $206 al año. Disney+ y Netflix sirven para lo mismo.")
        assert "Cancela Netflix en su app antes del" in tap(paid, "Dejar Netflix: $110 al año", "Listo")["message"]

        box.card(after(), "KFC URDESA", 9)
        mark = bring()
        assert "Van *1 de 5* en KFC" in bank.told(mark, "Pagaste *$9* en KFC")["message"], "lo aceptado se sigue en cada aviso"
        payday = int(re.search(r"sueldo del (\d+)", saving["question"])[1])
        days_left = next(days for days in range(1, 32) if (now + timedelta(days=1 + days)).day == payday)
        box.card(after(), "ZX9 VENTAS", 186 - amount - 2 * days_left)
        off = bank.told(bring(), "A este paso no llegas con los")["message"]
        assert f"los ${amount} que apartaste" in off, off
        box.card(after(), "NETFLIX.COM", 9.19)
        bring("Querías dejar Netflix y te volvió a cobrar")

        box.income(after(), "LEON PAZ ROSA MARIA", 300, "regalo")
        mark = bring()
        gift = asks(mark, "Te llegaron $300 de Rosa Leon. Ahora tienes $")
        assert gift["question"].endswith("Es más de lo que gastas en una semana. ¿Qué hacemos?"), gift
        assert "ya no cuenta como tuyo" in tap(gift, "No es mía", "Listo")["message"]
        assert "cuenta para gastar" in tap(gift, "Es para gastar", "cuenta para gastar")["message"], "puede cambiar de opinión"

        at = after()
        box.card(at - timedelta(minutes=2), "UBER *TRIP", 6)
        box.card(at, "UBER *TRIP", 6)
        double = asks(bring(), "Uber te cobró 2 veces $6")
        assert "Hice una sola compra. Pido el reverso" in tap(double, "Sí, dame el reclamo", "Hola. El")["message"]
        at = after()
        box.add(at, "Reverso de consumo", "Se realizó un reverso.", "Establecimiento: UBER *TRIP", "Valor: USD 6.00",
                f"Fecha: {at:%d/%m/%Y %H:%M}")
        bring("Es el cobro doble de Uber: tu reclamo salió.")

        box.card(after(), "PIZZERIA DE PRUEBA", 30)
        bring("Pagaste *$30* en Pizzeria de Prueba")
        box.income(after(), "PEREZ SOLIS ANA LUCIA", 10, "pizza")
        share = asks(bring(), "su parte de Pizzeria de Prueba")
        assert "Falta la parte de 1 persona: $10" in share["question"], share
        mark = speak("dale, hagámoslo")
        assert re.fullmatch(r"Hola, falta tu parte de Pizzeria de Prueba del \d+ \w+: \$10\. ¿Me la pasas hoy\?",
                            bank.told(mark, "Hola, falta tu parte")["message"]), "el mensaje va solo, listo para reenviar"
        assert {m["chatId"] for m in wa.sent[mark:]} == {FINANCE}, "Anton no le cobra a nadie"

        bank.told(speak("máximo 90 en comida"), "Listo, tope de *$90* en comida")
        going = bank.told(speak("cómo va lo acordado"), "Así va lo que acordamos")["message"]
        assert "KFC: 1 de 5 veces" in going and "Comida: $" in going and "Dejar Netflix" in going, going
        assert int(re.search(rf"Apartar \${amount}, a este paso llegas con \$(\d+)", going)[1]) > amount, "el regalo cuenta como suyo"

        spare = int(re.search(r"a este paso llegas con \$(\d+)", going)[1])
        has = float(re.search(r"\*\$([\d.]+)\*", text_of(say(FINANCE, LEO, "cuánto tengo?", "Leo", group=True)))[1])
        say(FINANCE, LEO, f"en el banco hay {round(has - spare + 2)}", "Leo", group=True)
        box.card(after(), "SWEET AND COFFEE", 8)
        short = asks(bring(), "¿Dónde recortamos para llegar?")
        assert "por los $8 de Sweet & Coffee" in short["question"], short
        top = re.fullmatch(r"Comida fuera: hasta (\$\d+), no \$\d+", short["options"][0])
        assert f"tope de *{top[1]}* en comida" in tap(short, top[0], "Listo")["message"]

        box.card(after(33 * 24 * 60), "FYBECA CENTRO", 5)
        mark = bring()
        bank.told(mark, "En 30 días pagaste 1 vez en KFC; antes, 10. Lo lograste.")
        offered = [m["question"] for m in wa.polls_to(FINANCE)]
        assert len([q for q in offered if "suscripciones" in q]) == 1 and len(offered) == len({*offered}), offered


def test_finance_told(tmp_path):
    with world(tmp_path) as w:
        wa, t3, say, fail = w.wa, w.t3, w.say, w.fail
        real = datetime.now(TZ)
        now = real.replace(day=26, hour=10, minute=0)
        if now < real:
            now = (now.replace(day=28) + timedelta(days=5)).replace(day=26)
        box = Mailbox(now)
        for days in range(1, 76, 3):
            shop = ("KFC URDESA", "UBER *TRIP", "FYBECA CENTRO", "SUPERMAXI CENTRO", "DE PRATI CENTRO")[days % 5]
            box.card(now - timedelta(days=days, hours=2), shop, 4 + days % 3)
        box.cash(now - timedelta(days=5), 40)
        bank = Bank(w, box, tmp_path)
        after = bank.after

        def leo(text: str) -> str:
            return text_of(say(FINANCE, LEO, text, "Leo", group=True))

        def page() -> dict:
            return _post(w, "page", {}, cookie)[1]

        def noted(amount: float) -> list[tuple]:
            return [(m["name"], m["category"]) for m in page()["moves"] if m["amount"] == amount and m["spend"]]

        join(w)
        after((now - real) / timedelta(minutes=1))
        bank.connect()
        intro = bank.told(0, "en los avisos de tu banco")
        cookie = _post(w, "open", {"ticket": intro["url"].split("=", 1)[1]})[2]
        bank.told(0, "¿Cuánto tienes ahora en el banco?")
        leo("en el banco hay 200")
        spent, wallet = page()["month"]["spent"], page()["wallet"]

        said = leo("gasté 4.6 en el sweet")
        assert "Anotado: Sweet, *$4.60*." in said and "Lo cuento como efectivo" in said, fail(said)
        told = page()
        assert noted(4.6) == [("Sweet", "Café y snacks")] and told["balance"] == 200, told["moves"][:3]
        assert told["wallet"] < wallet and spent < told["month"]["spent"] <= spent + 4.6, (spent, wallet, told["month"], told["wallet"])
        mark = len(wa.sent)
        box.card(after(), "SWEET AND COFFEE", 4.6)
        bank.run_google()
        assert bank.told(mark, "Sweet")["message"] == (
            "Pagaste *$4.60* en Sweet & Coffee. Es lo que me contaste.\nTe quedan *$195.40* en el banco.")
        assert noted(4.6) == [("Sweet & Coffee", "Café y snacks")], "el aviso y lo que contó son un solo gasto"

        mark = len(wa.sent)
        box.card(after(), "KFC URDESA", 6.5)
        bank.run_google()
        bank.told(mark, "Pagaste *$6.50* en KFC")
        assert "Ese ya me llegó de tu banco: KFC, *$6.50*" in leo("gasté 6.5 en kfc")
        assert len(noted(6.5)) == 1, "lo que el banco ya avisó no se suma otra vez"

        leo("gasté 8.4 en almuerzo")
        at, mark = after(), len(wa.sent)
        box.add(at, "Aviso de consumo", "Se realizó un consumo con tu tarjeta de débito.", "Valor: USD 8.40",
                f"Fecha: {at:%d/%m/%Y %H:%M}")
        bank.run_google()
        assert "Pagaste *$8.40* en Almuerzo" in bank.told(mark, "8.40")["message"]
        assert noted(8.4) == [("Almuerzo", "Comida fuera")] and not [
            m for m in wa.polls_to(FINANCE, mark) if "¿En qué fue?" in m["question"]], "no pregunta lo que ya le contaron"

        said = leo("gasté 3.3 en taxi en efectivo")
        assert "Anotado: Taxi, *$3.30*." in said and "tarjeta" not in said, fail(said)
        mark = len(wa.sent)
        box.card(after(), "UBER *TRIP", 3.3)
        bank.run_google()
        bank.told(mark, "Pagaste *$3.30* en Uber.")
        assert sorted(noted(3.3)) == [("Taxi", "Transporte"), ("Uber", "Transporte")], "en efectivo es otro gasto"
        assert "borré Taxi, *$3.30*" in leo("ese no") and noted(3.3) == [("Uber", "Transporte")]

        def proposed() -> str:
            mark = len(wa.sent)
            wa.say(FINANCE, LEO, "qué me propones", name="Leo", group=True)
            assert wa.wait_for(lambda b: bank.written(mark), 60), fail("no contestó qué propone")
            return bank.written(mark)[0].get("question") or bank.written(mark)[0]["message"]

        assert "Apartamos" not in proposed(), "sin sueldo, no propone apartar a días de fin de mes"
        early = (now.replace(day=28) + timedelta(days=5)).replace(day=8)
        mark = len(wa.sent)
        box.card(after((early - now) / timedelta(minutes=1)), "FYBECA CENTRO", 5)
        bank.run_google()
        bank.told(mark, "Pagaste *$5* en Fybeca")
        assert re.match(r"Llegas a fin de \w+ con unos \$\d+\. ¿Apartamos una parte\?", proposed())

        blocked = leo("arréglame esto")
        assert "cuando esa persona pide un hilo" in blocked and not t3.threads, fail(f"nada sale si no pide un hilo: {blocked}")
        w.llm.script.t3 = t3.base
        admin = f"http://127.0.0.1:{w.port}/admin/agent"
        approve(w, {"message": _http("POST", admin, {"addresses": [t3.base]}, key=ADMIN_KEY)[1]["agents"][0]["url"]})
        assert wa.wait_for(lambda b: _http("POST", f"{admin}/people", {"people": ["Leo"], "organization": "Los-Del-Paseo"},
                                           key=ADMIN_KEY)[0] == 200, 20), fail("permiso para Leo")
        said = leo("lanza un hilo para hacer la página en Los-Del-Paseo/web")
        assert "Lancé el hilo" in said and len(t3.threads) == 1, fail(said)
        mark = len(wa.sent)
        t3.finish([*t3.threads][0], "PR abierto.")
        done = bank.told(mark, "terminó el hilo")
        wa.say(FINANCE, LEO, "mergéalo", name="Leo", group=True, reply_to=(done["messageId"], FakeWhatsApp.BOT, done["message"]))
        bank.told(mark, "Se lo pasé a")


class Fund:
    def __init__(self, w, group: str, treasurer: str):
        self.w, self.group, self.treasurer = w, group, treasurer
        now = datetime.now(TZ)
        following = (now.replace(day=1) + timedelta(days=32)).replace(day=5, hour=10, minute=0)
        self.before = f"{now.replace(day=1) - timedelta(days=1):%Y-%m}"
        self.month, self.next_month, self.due = f"{now:%Y-%m}", f"{following:%Y-%m}", following

    def ask(self, sender: str, name: str, expect: int = 1, **args) -> dict:
        known = len(self.w.llm.script.fund)
        self.w.say(self.group, sender, f"@anton fondo {json.dumps(args, ensure_ascii=False)}", name, group=True, expect=expect)
        assert len(self.w.llm.script.fund) > known, self.w.fail(f"group_fund no respondió a {args}")
        return self.w.llm.script.fund[-1]

    def arrive(self, at: datetime) -> None:
        _move_clock(self.w.home, (at - datetime.now(TZ)).total_seconds())

    def entries(self, where: str = "1") -> list[tuple]:
        with sqlite3.connect(self.w.db) as conn:
            return conn.execute("SELECT kind, person, month, amount_cents, status FROM fund_entries WHERE chat = ? AND "
                                f"{where} ORDER BY id", (self.group,)).fetchall()

    def told(self, chat: str, mark: int, words: str, timeout: float = 30) -> dict:
        hit = self.w.wa.wait_for(lambda b: [m for m in b.sent_to(chat, mark) if words in m["message"]], timeout)
        assert hit, self.w.fail(f"esperaba «{words}» en {chat}: {self.w.wa.sent_to(chat, mark)}")
        return hit[0]


def _fund_post(w, name: str, body: dict, cookie: str = "") -> tuple[int, dict, str]:
    req = urllib.request.Request(f"http://127.0.0.1:{w.port}/g/api/fund/{name}", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Cookie": cookie})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read()), (resp.headers["Set-Cookie"] or "").split(";")[0]
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read()), ""


def _introduce(w, group: str, people: dict[str, str]) -> None:
    for person, name in people.items():
        w.wa.say(group, person, "buenas", name=name, group=True)
    assert w.wa.wait_for(lambda b: {"Camila", "Leo", "Mateo"} <= {row[0] for row in sqlite3.connect(w.db).execute(
        "SELECT name FROM people WHERE chat = ?", (group,))}, 30), w.fail("nadie quedó anotado en el grupo")


def test_fund(tmp_path):
    with world(tmp_path) as w:
        wa, fail = w.wa, w.fail
        join(w)
        _introduce(w, GROUP, {CAMILA: "Camila", LEO: "Leo", MATEO: "Mateo"})
        book = Fund(w, GROUP, CAMILA)
        setup = {"action": "configure", "treasurer": "Camila", "monthly_fee": 25, "next_fee": 30, "next_fee_from": book.next_month,
                 "due_day": 5, "members": ["Camila", "Leo", "Mateo"], "public_debts": True, "opening_balance": 100.1,
                 "opening_debts": [{"person": "Mateo", "amount": 10.05}]}

        assert "capitán" in book.ask(MARTA, "Marta", **setup)["error"], "una admin de WhatsApp no prende el fondo"
        incomplete = book.ask(CAPTAIN, "Capi", action="configure", monthly_fee=25)
        assert "tesorero" in incomplete["error"] and not book.entries(), incomplete
        started = book.ask(CAPTAIN, "Capi", **setup)
        assert started["treasurer"] == "Camila" and started["balance"] == "$100.10" and started["monthly_fee"] == "$25", started
        status = book.ask(LEO, "Leo", action="status")
        assert status["total_owed"] == "$85.05" and {d["person"]: d["owes"] for d in status["debts"]} == \
            {"Camila": "$25", "Leo": "$25", "Mateo": "$35.05"}, status
        assert all(row[3] == 2500 for row in book.entries("kind = 'charge'")) and len(book.entries("kind = 'charge'")) == 3

        assert "month" in book.ask(LEO, "Leo", action="pay")["error"] and not book.entries("kind = 'payment'")
        mark = len(wa.sent)
        paid = book.ask(LEO, "Leo", action="pay", month=book.month)
        assert paid["payment"]["status"] == "pending" and paid["payment"]["amount"] == "$25", paid
        asked = book.told(CAMILA, mark, "Leo dice que pagó $25")
        assert asked["path"] == "send-url-button" and not wa.polls_to(GROUP, mark), fail(f"confirma la tesorera, sin encuesta: {asked}")
        assert "ya estaba anotado" in book.ask(LEO, "Leo", action="pay", month=book.month)["message"]
        assert book.ask(LEO, "Leo", action="status")["balance"] == "$100.10", "un pago por confirmar no suma al saldo"
        for sender, name in ((MARTA, "Marta"), (LEO, "Leo"), (CAPTAIN, "Capi")):
            assert "solo lo hace quien lleva el fondo" in book.ask(sender, name, action="confirm")["error"]
        assert book.ask(CAMILA, "Camila", action="confirm", person="Leo")["balance"] == "$125.10"
        assert book.ask(CAMILA, "Camila", action="pay", month=book.month)["payment"]["status"] == "confirmed"

        assert book.ask(CAMILA, "Camila", action="spend", amount=12.35, note="Vasos")["balance"] == "$137.75"
        assert "solo lo hace quien lleva el fondo" in book.ask(LEO, "Leo", action="undo")["error"]
        assert book.ask(CAMILA, "Camila", action="undo")["entry"]["status"] == "void"
        assert book.ask(CAMILA, "Camila", action="adjust", amount=-0.1, note="Redondeo")["balance"] == "$150"
        spent = next(e for e in book.ask(LEO, "Leo", action="history")["entries"] if e["kind"] == "expense")
        assert (spent["status"], spent["author"], spent["decided_by"]) == ("void", "Camila", "Camila"), spent
        shown = text_of(w.say(GROUP, LEO, "@anton qué sabes de las cuotas?", "Leo", group=True))
        assert "saldo $150" in shown and "no es el tesorero" in shown and "nunca lo sumes" in shown, fail(shown)

        button = next(m for m in w.say(GROUP, LEO, '@anton fondo {"action": "page"}', "Leo", group=True) if m["path"] == "send-url-button")
        link = _page(button["url"])
        opened, page, cookie = _fund_post(w, "page", {"key": link["key"]})
        assert link["k"] == "fund" and opened == 200 and not cookie and not page["treasurer"] and page["balance"] == 15000, page
        assert {p["name"]: p["debt"] for p in page["people"]} == {"Camila": 0, "Leo": 0, "Mateo": 3505}, page

        wa.subjects[PASEO], wa.admins[PASEO] = "Paseo de prueba", {CAMILA}
        other = Fund(w, PASEO, CAMILA)
        foreign = other.ask(CAMILA, "Camila", action="status", chat=GROUP)
        assert "no tiene un fondo" in foreign["error"], foreign

        mark = len(wa.sent)
        book.arrive(book.due)
        ring = book.told(GROUP, mark, "Hoy vence la cuota")
        assert "$30" in ring["message"] and "$65.05" in ring["message"] and len(ring["mentions"]) == 3, ring
        charged = [row for row in book.entries("kind = 'charge'") if row[2] == book.next_month]
        assert len(charged) == 3 and {row[3] for row in charged} == {3000}, charged
        time.sleep(4)
        assert len(wa.sent_to(GROUP, mark)) == 1, fail("el recordatorio sale una sola vez")
        book.ask(CAMILA, "Camila", action="pay", month=book.next_month)
        book.ask(LEO, "Leo", action="pay", month=book.next_month)
        mark = len(wa.sent)
        w.deploy(REPO)
        time.sleep(3)
        assert len(book.entries("kind = 'charge'")) == 6 and not wa.sent_to(GROUP, mark), fail("un reinicio no cobra ni recuerda otra vez")
        book.arrive(book.due + timedelta(days=7))
        late = book.told(GROUP, mark, "Sigue pendiente la cuota")
        assert MATEO.split("@")[0] in late["message"] and late["mentions"] == [MATEO], fail(f"solo quien debe: {late}")
        assert len([m for m in wa.sent_to(GROUP) if "Cronjob" in m["message"]]) == 0


def test_fund_private(tmp_path):
    with world(tmp_path) as w:
        wa, fail, api = w.wa, w.fail, f"http://127.0.0.1:{w.port}/admin/fund"
        join(w)
        _introduce(w, GROUP, {CAMILA: "Camila", LEO: "Leo", MATEO: "Mateo"})
        book = Fund(w, GROUP, CAMILA)
        seed = {"chat": "Curso de prueba", "treasurer": "Camila", "monthly_fee": 25, "due_day": 5, "public_debts": False,
                "members": ["Leo", "Mateo", f"Sofi +{MARTA.split('@')[0]}"], "opening_balance": 80}
        assert _http("POST", api, seed)[0] == 404 and _http("POST", api, {**seed, "due_day": 40}, ADMIN_KEY)[0] == 400
        for _ in range(2):
            status, done = _http("POST", api, seed, ADMIN_KEY)
            assert status == 200 and done["balance"] == "$80" and done["debts"] == {"Leo": "$25", "Mateo": "$25", "Sofi": "$25"}, done
        assert len(book.entries("kind = 'charge'")) == 3, "configurar dos veces no cobra dos veces"

        seen = book.ask(MATEO, "Mateo", action="status")
        assert seen["total_owed"] == "$75" and not {"debts", "up_to_date"} & set(seen), seen
        book.ask(CAMILA, "Camila", action="adjust", person="Mateo", amount=5, note="Multa")
        assert "Multa" not in json.dumps(book.ask(LEO, "Leo", action="history"), ensure_ascii=False)

        mark = len(wa.sent)
        book.ask(LEO, "Leo", action="page")
        own = book.told(LEO, mark, "debes $25")
        assert not [m for m in wa.sent_to(GROUP, mark) if m["path"] == "send-url-button"], "su deuda no sale en el grupo"
        mine = _page(own["url"])["key"]
        status, page, phone = _fund_post(w, "page", {"key": mine})
        assert status == 200 and [p["name"] for p in page["people"]] == ["Leo"] and phone, page
        assert _fund_post(w, "page", {"key": mine})[0] == 403, "un enlace privado no se abre en otro teléfono"
        assert _fund_post(w, "page", {"key": mine}, phone)[0] == 200

        mark = len(wa.sent)
        first = book.ask(LEO, "Leo", action="pay", month=book.month)["payment"]["id"]
        desk = _page(book.told(CAMILA, mark, "Leo dice que pagó")["url"])["key"]
        second = book.ask(MATEO, "Mateo", action="pay", month=book.month, amount=30)["payment"]["id"]
        assert _fund_post(w, "confirm", {"key": mine, "id": first}, phone)[0] == 403, "solo confirma quien lleva el fondo"
        assert _fund_post(w, "confirm", {"key": "x" * 32, "id": first})[0] == 403
        status, page, tablet = _fund_post(w, "page", {"key": desk})
        assert status == 200 and page["treasurer"] and [p["id"] for p in page["pending"]] == [first, second], page
        mark = len(wa.sent)
        status, page, _ = _fund_post(w, "confirm", {"key": desk, "id": first}, tablet)
        assert status == 200 and page["balance"] == 10500 and page["told"] and [p["id"] for p in page["pending"]] == [second], page
        assert page["people"][0]["months"][book.month] == {"state": "paid", "amount": 2500}, page
        assert "confirmado" in book.told(LEO, mark, "Tu pago de $25")["message"] and not wa.sent_to(GROUP, mark)
        assert _fund_post(w, "confirm", {"key": desk, "id": first}, tablet)[0] == 400, "un pago se confirma una sola vez"
        assert _fund_post(w, "reject", {"key": desk, "id": second}, tablet)[1]["balance"] == 10500
        book.told(MATEO, mark, "no encontró tu pago")
        assert [row[4] for row in book.entries("kind = 'payment'")] == ["confirmed", "void"]

        private = text_of(w.say(MATEO, MATEO, "qué sabes de las cuotas?", "Mateo"))
        assert "«Curso de prueba» debes $30" in private, fail(f"su deuda sale del fondo: {private}")
        wa.subjects[PASEO] = "Paseo de prueba"
        other = Fund(w, PASEO, CAMILA)
        assert "no tiene un fondo" in other.ask(CAMILA, "Camila", action="confirm", entry_id=second)["error"]
        status, _ = _http("POST", api, {**seed, "chat": "Paseo de prueba", "members": ["Camila"]}, ADMIN_KEY)
        assert status == 200 and "no hay un movimiento" in other.ask(CAMILA, "Camila", action="undo", entry_id=first)["error"]

        for file, words in (("fund.js", "Pagos por confirmar"), ("fund.css", ".fund-sum"), ("app.js", "fund.js?v=")):
            served = _http("GET", f"http://127.0.0.1:{w.port}/g/{file}")
            assert served[0] == 200 and words in served[1]["text"], file

        book.ask(LEO, "Leo", action="pay", month=book.next_month)
        status, done = _http("POST", api, {"chat": "Curso de prueba", "treasurer": "Leo"}, ADMIN_KEY)
        assert status == 200 and done["treasurer"] == "Leo"
        assert _fund_post(w, "page", {"key": desk}, tablet)[1]["treasurer"] is False, "quien ya no lleva el fondo no confirma"

        mark = len(wa.sent)
        book.arrive(book.due)
        due = book.told(MATEO, mark, "debes $55")
        assert "Curso de prueba" in due["message"], due
        time.sleep(3)
        assert len(wa.sent_to(MATEO, mark)) == 1 and not wa.sent_to(LEO, mark), fail("quien pagó o avisó no recibe recordatorio")
        assert not [m for m in wa.sent_to(GROUP, mark)], fail("con deudas privadas el recordatorio no sale en el grupo")


def test_project_channel(tmp_path):
    community = "120363000000000061@g.us"
    announce = "120363000000000062@g.us"
    proj_a = "120363000000000063@g.us"
    proj_b = "120363000000000064@g.us"
    other = "120363000000000065@g.us"

    with world(tmp_path) as w:
        wa, say, fail, llm = w.wa, w.say, w.fail, w.llm
        wa.admins[community] = {CAPTAIN}
        wa.subjects[community] = "Comunidad Labs"
        wa.group_flags[community] = {"isCommunity": True}
        wa.admins[announce] = {CAPTAIN}
        wa.subjects[announce] = "Avisos Labs"
        wa.group_flags[announce] = {"isCommunityAnnounce": True, "announce": True}
        wa.admins[proj_a] = {CAPTAIN, MARTA}
        wa.subjects[proj_a] = "Pixel Quest"
        wa.descriptions[proj_a] = "Juego 2D pixel art para el jam de mayo"
        wa.admins[proj_b] = {CAPTAIN}
        wa.subjects[proj_b] = "Startup Silenciosa"
        wa.descriptions[proj_b] = "MVP de logística"
        wa.admins[other] = {MARTA}
        wa.subjects[other] = "Grupo Normal"

        w.github.repo("labs/pixel-client", {"main": {"README.md": "Cliente"}}, pulls={
            11: {"title": "Combate", "body": "Sistema de golpes", "comments": [], "files": []}})
        w.github.repos["labs/pixel-client"]["joined"] = True
        w.github.repo("labs/pixel-server", {"main": {"README.md": "Servidor"}})
        w.github.repos["labs/pixel-server"]["joined"] = True
        w.github.repo("labs/secret-other", {"main": {"README.md": "Privado ajeno"}})
        w.github.repos["labs/secret-other"]["joined"] = True
        w.github.repo("labs/startup-core", {"main": {"README.md": "Core"}}, pulls={
            5: {"title": "Rutas", "body": "Cálculo de entregas", "comments": [], "files": []}})
        w.github.repos["labs/startup-core"]["joined"] = True

        wa.event(community, CAPTAIN, "anton_added", "[anton added]")
        wa.event(announce, CAPTAIN, "anton_added", "[anton added]")
        wa.event(proj_a, CAPTAIN, "anton_added", "[anton added]")
        hello = wa.wait_for(lambda b: b.sent_to(proj_a), 60)
        assert hello and "Soy Anton, un bot" in hello[0]["message"] and "Pixel Quest" in hello[0]["message"], fail(str(hello))
        assert wa.wait_for(lambda _: all(
            sqlite3.connect(w.db).execute("SELECT 1 FROM groups WHERE chat = ?", (c,)).fetchone()
            for c in (community, announce)
        ), 30), fail("grupos de comunidad registrados")
        time.sleep(2)
        assert not wa.sent_to(community), f"comunidad no recibe INTRO: {wa.sent_to(community)}"
        assert not wa.sent_to(announce), f"grupo de anuncios no recibe INTRO: {wa.sent_to(announce)}"
        with sqlite3.connect(w.db) as conn:
            stored_a = json.loads(conn.execute("SELECT data FROM groups WHERE chat = ?", (proj_a,)).fetchone()[0])
            stored_ann = json.loads(conn.execute("SELECT data FROM groups WHERE chat = ?", (announce,)).fetchone()[0])
        assert stored_a["description"] == "Juego 2D pixel art para el jam de mayo", stored_a
        assert stored_ann.get("is_community_announce") is True and stored_ann.get("announce") is True, stored_ann

        asked = len(llm.requests)
        say(proj_a, CAPTAIN, "@anton qué descripción tiene este grupo?", "Capi", group=True)
        prompt_desc = "\n".join(
            flatten(r["messages"][-1]["content"]) for r in llm.requests[asked:]
            if r["messages"] and r["messages"][-1]["role"] == "user"
        )
        assert "Descripción del grupo: Juego 2D pixel art para el jam de mayo" in prompt_desc, prompt_desc

        admin_agent = f"http://127.0.0.1:{w.port}/admin/agent"
        approve(w, {"message": _http("POST", admin_agent, {"addresses": [w.t3.base]}, key=ADMIN_KEY)[1]["agents"][0]["url"]})
        assert wa.wait_for(lambda b: [m for m in b.sent_to(CAPTAIN) if "quedó vinculado" in m["message"]], 30)

        enabled = text_of(say(proj_a, CAPTAIN, "@anton prende modo proyecto", "Capi", group=True))
        assert "Modo proyecto prendido" in enabled, fail(enabled)

        asked = len(llm.requests)
        no_mention = text_of(say(proj_a, CAPTAIN, "cómo va el proyecto?", "Capi", group=True))
        assert "Todo claro" in no_mention, fail(no_mention)
        prompt_proj = "\n".join(
            flatten(r["messages"][-1]["content"]) for r in llm.requests[asked:]
            if r["messages"] and r["messages"][-1]["role"] == "user"
        )
        assert "PROJECT (canal de proyecto activo):" in prompt_proj, prompt_proj
        assert "Juego 2D pixel art para el jam de mayo" in prompt_proj, prompt_proj
        assert "labs/pixel-client, labs/pixel-server" in prompt_proj, prompt_proj
        assert "Proyecto de T3 Code por defecto: paseo-web" in prompt_proj, prompt_proj
        assert "https://docs.example.test/pixel" in prompt_proj and "Demo el viernes" in prompt_proj, prompt_proj
        assert "nadie te pasó el historial" not in prompt_proj, prompt_proj

        say(proj_a, CAPTAIN, "/new", "Capi", group=True, expect=0)
        with sqlite3.connect(w.db) as conn:
            logged = conn.execute("SELECT 1 FROM messages WHERE chat = ? AND text LIKE '%cómo va el proyecto%'", (proj_a,)).fetchone()
        assert logged is not None, "los mensajes en modo proyecto siguen guardándose en el diario"

        launched = text_of(say(proj_a, CAPTAIN, "lanza hilo del proyecto", "Capi", group=True))
        assert "Ajuste pixel" in launched, fail(launched)
        launch_args = next(a for n, a in w.t3.calls if n == "t3_thread_launch")
        assert launch_args.get("projectId") == "p-paseo", launch_args

        toggled = text_of(say(proj_a, CAPTAIN, "apaga respuesta automática", "Capi", group=True))
        assert "actualicé" in toggled, fail(toggled)
        before = len(llm.requests)
        say(proj_a, CAPTAIN, "cómo va el proyecto sin mención?", "Capi", group=True, expect=0)
        assert len(llm.requests) == before, "con always_reply apagado no gasta modelo sin mención"
        assert "Todo claro" in text_of(say(proj_a, CAPTAIN, "@anton cómo va el proyecto?", "Capi", group=True))

        for bad_ask in ("@anton apaga modo proyecto", "@anton vincula repo labs/secret-other",
                        "@anton cambia t3_project", "@anton programa seguimiento diario"):
            refused = text_of(say(proj_a, MARTA, bad_ask, "Marta", group=True))
            assert "solo el capitán" in refused, fail(f"admin no capitán debe ser rechazado para «{bad_ask}»: {refused}")
        status_marta = json.loads(text_of(say(proj_a, MARTA, "@anton estado del proyecto", "Marta", group=True)))
        assert status_marta["enabled"] is True and status_marta["repos"] == ["labs/pixel-client", "labs/pixel-server"] \
            and status_marta["t3_project"] == "paseo-web" and status_marta["schedules"] == [], status_marta

        state = _http("GET", f"http://127.0.0.1:{w.port}/admin/status", key=ADMIN_KEY)[1]
        proj_group = next(g for g in state["groups"] if g["name"] == "Pixel Quest")
        assert proj_group["project"]["enabled"] is True and proj_group["project"]["always_reply"] is False \
            and proj_group["project"]["repos"] == ["labs/pixel-client", "labs/pixel-server"], proj_group

        admin_proj = f"http://127.0.0.1:{w.port}/admin/project"
        assert _http("POST", admin_proj, {"chat": proj_b})[0] == 404
        code, configured = _http("POST", admin_proj, {
            "chat": proj_b,
            "name": "Startup Silenciosa",
            "focus": "MVP de entregas rápidas",
            "repos": ["labs/startup-core"],
            "always_reply": True,
            "schedules": [
                {"kind": "daily", "time": "09:00", "focus": "revisar repo y bloqueos", "quiet_if_nothing": True},
            ],
        }, key=ADMIN_KEY)
        assert code == 200 and configured["chat"] == proj_b and configured["repos"] == ["labs/startup-core"] \
            and configured["session_ready"] is False, configured
        with sqlite3.connect(w.db) as conn:
            assert conn.execute("SELECT 1 FROM sessions WHERE chat = ?", (proj_b,)).fetchone() is None

        now = datetime.now(TZ)
        tomorrow_0905 = (now + timedelta(days=1)).replace(hour=9, minute=5, second=0, microsecond=0)
        _move_clock(w.home, (tomorrow_0905 - now).total_seconds())
        time.sleep(3)
        with sqlite3.connect(w.db) as conn:
            pending_turns = conn.execute("SELECT COUNT(*) FROM turns WHERE chat = ?", (proj_b,)).fetchone()[0]
            saved_before = json.loads(conn.execute("SELECT data FROM projects WHERE chat = ?", (proj_b,)).fetchone()[0])
        assert pending_turns == 0 and saved_before["schedules"][0]["last_run_at"] == "", saved_before

        mark, asked = len(wa.sent), len(llm.requests)
        say(proj_b, CAPTAIN, "arrancamos", "Capi", group=True)
        update = wa.wait_for(lambda b: [m for m in b.sent_to(proj_b, mark) if "Actualización programada" in m["message"]], 60)
        assert update and "PR #5 «Rutas»" in update[0]["message"], fail(f"actualización en grupo silencioso: {update}")
        prompt_sched = "\n".join(
            flatten(r["messages"][-1]["content"]) for r in llm.requests[asked:]
            if r["messages"] and r["messages"][-1]["role"] == "user"
        )
        assert "PROJECT (canal de proyecto activo):" in prompt_sched and "MVP de entregas rápidas" in prompt_sched \
            and "GitHub: aquí ya lees labs/startup-core" in prompt_sched, prompt_sched
        time.sleep(4)
        assert len([m for m in wa.sent_to(proj_b, mark) if "Actualización programada" in m["message"]]) == 1, \
            "el seguimiento diario no dispara dos veces el mismo día"

        code, with_quiet = _http("POST", admin_proj, {
            "chat": proj_b,
            "add_schedule": {"kind": "daily", "time": "14:00", "focus": "chequeo sin novedades", "quiet_if_nothing": True},
        }, key=ADMIN_KEY)
        assert code == 200 and len(with_quiet["schedules"]) == 2, with_quiet
        tomorrow_1405 = tomorrow_0905.replace(hour=14, minute=5)
        mark, asked = len(wa.sent), len(llm.requests)
        _move_clock(w.home, (tomorrow_1405 - now).total_seconds())
        assert wa.wait_for(lambda _: any("chequeo sin novedades" in json.dumps(r, ensure_ascii=False)
                                         for r in llm.requests[asked:]), 60), fail("el turno silencioso llega al modelo")
        time.sleep(4)
        assert not wa.sent_to(proj_b, mark), f"[SILENT] debe callar cuando no hay novedades: {wa.sent_to(proj_b, mark)}"
        with sqlite3.connect(w.db) as conn:
            saved_b = json.loads(conn.execute("SELECT data FROM projects WHERE chat = ?", (proj_b,)).fetchone()[0])
        assert all(s["last_slot"] == tomorrow_1405.strftime("%Y-%m-%d") and s["last_run_at"] for s in saved_b["schedules"]), saved_b

        code, with_interval = _http("POST", admin_proj, {
            "chat": proj_b,
            "add_schedule": {"kind": "interval", "every_hours": 2, "focus": "pulso cada 2 horas", "quiet_if_nothing": False},
        }, key=ADMIN_KEY)
        assert code == 200 and len(with_interval["schedules"]) == 3, with_interval
        mark = len(wa.sent)
        _move_clock(w.home, (tomorrow_1405 + timedelta(hours=2, minutes=5) - now).total_seconds())
        pulse = wa.wait_for(lambda b: [m for m in b.sent_to(proj_b, mark) if "Pulso de Startup Silenciosa" in m["message"]], 60)
        assert pulse, fail("el seguimiento por intervalo dispara en su ventana")
        time.sleep(4)
        assert len(wa.sent_to(proj_b, mark)) == 1, "el intervalo no dispara dos veces"

        say(other, MARTA, "hola sin mención", "Marta", group=True, expect=0)
        asked = len(llm.requests)
        other_status = json.loads(text_of(say(other, MARTA, "@anton estado del proyecto", "Marta", group=True)))
        assert other_status["enabled"] is False and other_status["repos"] == [], other_status
        other_prompt = "\n".join(
            flatten(r["messages"][-1]["content"]) for r in llm.requests[asked:]
            if r["messages"] and r["messages"][-1]["role"] == "user"
        )
        assert "PROJECT (canal de proyecto activo)" not in other_prompt and "labs/startup-core" not in other_prompt \
            and "labs/pixel-client" not in other_prompt, other_prompt
        denied_repo = text_of(say(other, MARTA, "@anton mira repo labs/startup-core", "Marta", group=True))
        assert "no puedo entrar" in denied_repo, fail(f"repo privado de otro canal no se filtra: {denied_repo}")
