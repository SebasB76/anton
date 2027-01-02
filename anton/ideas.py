from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from .money import DAY, Move, Outlook, Picture, Split, midnight, month_start
from .store import iso, parse
from .wording import WHERE, count, early, listed, month_name, payday_name, short_date, some, usd

TRIM = ("Comida fuera", "Café y snacks", "Ocio", "Compras", "Transporte")
ALIKE = ({"Netflix", "Disney+", "HBO Max", "YouTube", "Amazon Prime"}, {"ChatGPT", "Claude"}, {"Spotify", "YouTube"},
         {"Google One", "iCloud"})
MONTH = timedelta(days=30)
STILL_OWED = timedelta(days=3)
STILL_CLAIMED = timedelta(days=15)
CHARGED_BY = timedelta(days=5)
CLOSES = timedelta(hours=9)
MOST_SUBSCRIPTIONS = 9
WORTH_SETTING_APART = 7
FIRST = 1e6
NOT_AGAIN = "Listo, no te lo vuelvo a proponer."
EXPIRED = "Esa idea ya venció. Si vuelve a hacer falta, te la propongo con los números al día."
NOTHING_NEW = "Por ahora no veo otra idea en tus movimientos. Si aparece una, te escribo."


@dataclass
class Idea:
    key: str
    question: str
    options: list[tuple[str, dict]]
    worth: float = 0.0
    told: str = ""


def _no(*keys: str, said: str = NOT_AGAIN) -> dict:
    return {"no": list(keys), "said": said}


def _by(p: Picture, date: datetime | None = None) -> str:
    if date:
        return f"al {_day(date)}"
    return f"al {payday_name(p)}" if p.payday else f"a fin de {month_name(p.until - DAY)}"


def _day(at: datetime) -> str:
    return short_date(at - DAY if at.hour == at.minute == 0 else at)


def goal(p: Picture, data: dict, told: str = "") -> Idea | None:
    if p.balance is None or p.leftover is None or p.hides_forecast:
        return None
    amounts = [amount for amount in dict.fromkeys(5 * int(p.leftover * part / 5) for part in (0.5, 0.25, 0.75)) if amount > 0]
    if not amounts:
        return None
    return Idea("goal", f"Llegas {_by(p)} con {some(p.leftover)}. ¿Apartamos una parte? Te aviso si a tu ritmo no alcanza.",
                [*((f"Apartar {usd(amount)}: hasta {usd(int((p.free - amount) / p.days))} al día", _goal(p, amount))
                   for amount in amounts), ("No, gracias", _no())], 12 * amounts[0], told)


def _goal(p: Picture, amount: float, more: float = 0) -> dict:
    return {"plan": {"kind": "goal", "amount": amount, "more": more, "since": iso(p.now), "until": iso(p.until),
                     "check": iso(p.until + CLOSES), "ok": True}}


def _limit(p: Picture, until: datetime, usual: float, **over) -> dict:
    return {"plan": {"kind": "limit", "since": iso(p.now), "until": iso(until), "check": iso(until + CLOSES), "usual": usual, **over}}


def cut(p: Picture, data: dict, told: str = "") -> Idea | None:
    if p.leftover is None or p.leftover >= 0 or p.free <= 0 or p.hides_forecast:
        return None
    need, expected = -p.leftover, defaultdict(float)
    for m in p.usual:
        if m.category in TRIM:
            expected[m.category] += p.cost(m) / p.usual_days * p.days
    ranked = sorted(expected, key=lambda c: -expected[c])
    groups = [[c] for c in ranked] + [ranked[:n] for n in range(2, len(ranked) + 1)]
    fits = [(group, total, int(total - need)) for group in groups if (total := sum(expected[c] for c in group)) - need >= total / 4]
    singles = [each for each in fits if len(each[0]) == 1 and each[2] >= 1]
    chosen = singles[:3] or [each for each in fits if each[2] >= 1][:1]
    if not chosen:
        return None
    when = f"La plata se te acaba el {p.runs_out.day}, {early(p)}." if p.payday else \
        f"La plata se te acaba el {p.runs_out.day} de {month_name(p.runs_out)}."
    return Idea(f"cut:{iso(p.until)}", f"{told or when} ¿Dónde recortamos para llegar? Con cada gasto te digo cuánto queda.",
                [*((f"{listed(group)}: hasta {usd(cap)}, no {usd(round(total))}",
                    _limit(p, p.until, round(total), of=group, amount=cap)) for group, total, cap in chosen),
                 ("No, gracias", _no())], 2 * FIRST)


def habits(p: Picture) -> list[Idea]:
    if not p.moves or p.now - p.moves[0].at < MONTH:
        return []
    visits, month_from_now = defaultdict(list), midnight(p.now) + MONTH + DAY
    for m in p.spends(p.now - MONTH, p.now + DAY):
        if m.category in TRIM and not m.person and m.key == m.label and m.label not in p.fixed_labels:
            visits[m.label].append(m)
    found = []
    for label, each in visits.items():
        times, total = len(each), sum(p.cost(m) for m in each)
        if times < 4:
            continue
        half, saved = times // 2, round(total * (1 - times // 2 / times))
        tops = dict.fromkeys(n for n in (half, 3 * times // 4) if n < times)
        found.append(Idea(f"habit:{label}", f"Pagaste {times} veces en {label} en 30 días: {usd(round(total))}. Con {half} te "
                          f"quedan {usd(saved)} al mes, {usd(12 * saved)} al año. ¿Le ponemos tope?",
                          [*((f"Hasta {n} veces en 30 días", _limit(p, month_from_now, times, label=label, times=n))
                             for n in tops), ("Déjalo así", _no())], 12 * saved))
    return found


def jump(p: Picture) -> Idea | None:
    month = p.month()
    if month.same_days is None or month.end <= p.now:
        return None
    ends = month_start(month.start + 32 * DAY)
    latest, earlier = dict(p.by_category(month.start, month.end)), dict(p.by_category(month.before, month.cut))
    whole = dict(p.by_category(month.before, month.start))
    found = []
    for category in TRIM:
        spent, before = latest.get(category, 0), earlier.get(category, 0)
        rest = (ends - p.now) / (ends - month.start)
        pace = round(spent + whole.get(category, 0) * rest)
        tops = [top for top in dict.fromkeys((round(whole.get(category, 0)), round((spent + pace) / 2))) if spent + 1 < top < pace]
        if before and spent - before >= max(8, 0.3 * before) and tops:
            found.append(Idea(f"jump:{category}", f"{WHERE[category][0].upper()}{WHERE[category][1:]} llevas {usd(round(spent))} "
                              f"este mes, {usd(round(spent - before))} más que en {month_name(month.before)} a esta fecha. "
                              f"{'' if p.hides_forecast else f'Si sigues igual cierras en {usd(pace)}. '}¿Le ponemos tope?",
                              [*((f"Hasta {usd(top)} este mes", _limit(p, ends, pace, of=[category], amount=top)) for top in tops),
                               ("Está bien así", _no())], pace - tops[0]))
    return max(found, key=lambda idea: idea.worth, default=None)


def _uses(label: str, amount: float) -> str:
    return f"use:{label}:{amount}"


def _drop(label: str, amount: float, next_charge: datetime, now: datetime) -> dict:
    return {"kind": "drop", "label": label, "amount": amount, "since": iso(now), "due": iso(next_charge),
            "check": iso(next_charge + CHARGED_BY)}


def subscriptions(p: Picture, data: dict) -> Idea | None:
    refused = {*data.get("no", [])}
    paid = [f for f in p.fixed if f.category == "Suscripciones" and f.next > p.now and _uses(f.label, f.amount) not in refused
            and f"drop:{f.label}" not in data.get("plans", {})]
    paid = sorted(paid, key=lambda f: -f.amount)[:MOST_SUBSCRIPTIONS]
    if not paid:
        return None
    keys, month, labels = [_uses(f.label, f.amount) for f in paid], sum(f.amount for f in paid), {f.label for f in paid}
    alike = next((sorted(group & labels) for group in ALIKE if len(group & labels) > 1), None)
    if len(paid) == 1:
        question = f"{paid[0].label} te cuesta {usd(month)} al mes, {usd(round(12 * month))} al año. ¿Lo sigues usando?"
    else:
        question = f"Pagas {len(paid)} suscripciones: {usd(month)} al mes, {usd(round(12 * month))} al año." \
                   f"{f' {listed(alike)} sirven para lo mismo.' if alike else ''} ¿Dejas alguna?"
    return Idea("|".join(keys), question,
                [*((f"Dejar {f.label}: {usd(round(12 * f.amount))} al año",
                    {"plan": _drop(f.label, f.amount, f.next, p.now), "no": keys}) for f in paid),
                 ("Sí, lo uso" if len(paid) == 1 else "Las uso todas",
                  _no(*keys, said="Listo, no te pregunto más por eso, salvo que suba."))], 12 * paid[0].amount)


def pricier(p: Picture, m: Move, before: float, told: str) -> Idea | None:
    fixed = next((f for f in p.fixed if f.label == m.label and f.category == "Suscripciones"), None)
    if not fixed:
        return None
    key = _uses(m.label, m.amount)
    return Idea(key, f"Son {usd(round(12 * (m.amount - before)))} más al año, {usd(round(12 * m.amount))} en total. ¿Lo sigues usando?",
                [(f"Dejar {m.label}", {"plan": _drop(m.label, m.amount, fixed.next, p.now), "no": [key]}),
                 ("Sí, lo uso", _no(key, said="Listo, no te pregunto más por eso, salvo que suba."))], told=told)


def claim(m: Move, twin: Move, told: str) -> Idea:
    asked = (f"Hola. El {m.at:%d/%m/%Y} {m.label} me cobró 2 veces {usd(m.amount)}: a las {twin.at:%H:%M} y a las {m.at:%H:%M}. "
             "Hice una sola compra. Pido el reverso del segundo cobro.")
    plan = {"kind": "claim", "id": m.id, "label": m.label, "amount": m.amount, "since": iso(m.at), "say": asked,
            "check": iso(m.at + STILL_CLAIMED)}
    return Idea(f"claim:{m.id}", "¿Fue una sola compra?",
                [("Sí, dame el reclamo", {"plan": plan}), ("No, fueron 2", _no(said="Listo, cuentan las 2."))], told=told)


def owed(p: Picture, split: Split, told: str = "", again: bool = False) -> Idea | None:
    if split.missing <= 0:
        return None
    who = "1 persona" if split.missing == 1 else f"{split.missing} personas"
    asked = f"Hola, falta tu parte de {split.buy.label} del {short_date(split.buy.at)}: {usd(split.share)}. ¿Me la pasas hoy?"
    plan = {"kind": "owed", "id": split.buy.id, "label": split.buy.label, "amount": split.share, "since": iso(p.now),
            "missing": split.missing, "say": asked, "check": iso(p.now + STILL_OWED)}
    each = "" if split.missing == 1 else " cada una"
    question = f"{'Sigue faltando' if again else 'Falta'} la parte de {who}: {usd(split.share)}{each}. ¿Te doy el mensaje para cobrar?"
    return Idea(f"owed:{split.buy.id}", question if told else f"De {split.buy.label}: {question[0].lower()}{question[1:]}",
                [("Sí, dame el mensaje", {"plan": plan}),
                 ("Ya me pagaron", {"ignore": f"paid:{split.buy.id}", **_no(said="Listo, ya no te deben nada de eso.")}),
                 ("No la dividí", {"ignore": f"split:{split.buy.id}", **_no(said="Listo, cuenta completo como gasto tuyo.")})],
                FIRST + split.share * split.missing, told)


def windfall(p: Picture, data: dict, m: Move, told: str) -> Idea | None:
    seen = sum(k.kind == "in" and k.label == m.label for k in p.moves)
    if m.kind != "in" or m.salary or m.settles or m.through is not None or seen > 2 or m.canceled \
            or p.payday and m.label == p.payday.label or p.balance is None or p.leftover is None or m.amount < 7 * p.everyday:
        return None
    set_apart = (data.get("plans", {}).get("goal") or {}).get("amount", 0)
    spare = min(m.amount, p.leftover - set_apart)
    amounts = [amount for amount in dict.fromkeys(5 * int(spare * part / 5) for part in (0.5, 1)) if amount > 0]
    if not amounts:
        return None
    return Idea(f"windfall:{m.id}", "Es más de lo que gastas en una semana. ¿Qué hacemos?",
                [*((f"Apartar {usd(amount)}", _goal(p, set_apart + amount, amount if set_apart else 0)) for amount in amounts),
                 ("Es para gastar", _no(said="Listo, cuenta para gastar.")),
                 ("No es mía", {"not_mine": m.label, **_no(said=f"Listo, lo que te llega de {m.name} ya no cuenta como tuyo.")})],
                told=told)


def is_open(data: dict, idea: Idea | None) -> bool:
    return idea is not None and idea.key not in data.get("no", []) and idea.key not in data.get("chosen", {}) and not (
        idea.key == "goal" and "goal" in data.get("plans", {}))


def best(p: Picture, data: dict, repeat: bool = False) -> Idea | None:
    if p.balance is not None and p.balance < 0:
        return None
    saving = goal(p, data) if p.payday or p.days >= WORTH_SETTING_APART else None
    found = [cut(p, data), *(owed(p, split) for split in p.splits), saving, *habits(p), jump(p), subscriptions(p, data)]
    return max((idea for idea in found if is_open(data, idea) and (repeat or idea.key not in data.get("ideas", {}))), key=lambda idea: idea.worth, default=None)


def _name(plan: dict) -> str:
    return {"goal": lambda: f"goal:{plan['until']}" if plan.get("dated") else "goal", "limit": lambda: f"limit:{plan.get('label') or '+'.join(plan['of'])}",
            "drop": lambda: f"drop:{plan['label']}"}.get(plan["kind"], lambda: f"{plan['kind']}:{plan.get('id')}")()


def keep(data: dict, plan: dict, key: str = "") -> None:
    plans, name = data.setdefault("plans", {}), _name(plan)
    if key:
        data.setdefault("chosen", {})[key] = [name, plans.get(name)]
    plans[name] = plan


def _end(data: dict, name: str, refuse: bool = False) -> None:
    data.get("plans", {}).pop(name, None)
    for key in [key for key, (each, _) in data.get("chosen", {}).items() if each == name]:
        del data["chosen"][key]
        data["ideas"].pop(key, None)
        if refuse:
            data.setdefault("no", []).append(key)


def choose(p: Picture, data: dict, key: str, option: str) -> tuple[dict, list[str]]:
    do = dict(map(tuple, data.get("ideas", {}).get(key, {}).get("options", []))).get(option)
    if do is None:
        return {}, [EXPIRED] if option else []
    name, before = data.get("chosen", {}).pop(key, (None, None))
    if name:
        data["plans"].pop(name, None)
        if before:
            data["plans"][name] = before
    refused = {key, *(each for _, other in data["ideas"][key]["options"] for each in other.get("no", []))}
    data["no"] = [each for each in data.get("no", []) if each not in refused]
    if (data.get("asking") or {}).get("key") == key:
        data["asking"] = None
    if "plan" not in do:
        data["no"] += [key, *do["no"]]
        return do, [do["said"]]
    if (parse(do["plan"].get("until")) or p.now) < p.now:
        return {}, [EXPIRED]
    data["no"] += do.get("no", [])
    keep(data, do["plan"], key)
    return do, accepted(p, do["plan"])


def _measure(plan: dict) -> str:
    return f"en {plan['label']}" if plan.get("label") else listed([WHERE[c] for c in plan["of"]])


def accepted(p: Picture, plan: dict) -> list[str]:
    kind = plan["kind"]
    if kind == "goal":
        ahead, date = _ahead(p, plan)
        per_day = int((ahead.free - plan["amount"]) / ahead.days)
        apart = f"*{usd(plan['more'])}* más: van *{usd(plan['amount'])}*" if plan["more"] else f"*{usd(plan['amount'])}*"
        return [f"Listo, apartamos {apart}.\nGasta hasta *{usd(per_day)} al día* y llegas {_by(p, date)} con eso."]
    if kind == "limit":
        top = count(plan["times"], "vez", "veces") if "times" in plan else usd(plan["amount"])
        return [f"Listo, tope de *{top}* {_measure(plan)} hasta el {_day(parse(plan['until']).astimezone(p.tz))}.\n"
                "Con cada pago te digo cómo vas."]
    if kind == "drop":
        return [f"Listo. Cancela {plan['label']} en su app antes del {short_date(parse(plan['due']).astimezone(p.tz))}, que es "
                "cuando cobra.\nTe digo si te vuelve a cobrar o si ya no."]
    whom = "a tu banco. Te aviso cuando te devuelvan la plata" if kind == "claim" else "a quien falta. Yo no le escribo a nadie"
    return [f"Copia este mensaje y mándaselo {whom}.", plan["say"]]


def _used(p: Picture, plan: dict) -> float:
    since = parse(plan["since"])
    hits = [m for m in p.spends(since, parse(plan["until"])) if m.at > since and _counts(plan, m)]
    return len(hits) if "times" in plan else round(sum(p.cost(m) for m in hits), 2)


def _counts(plan: dict, m: Move) -> bool:
    return m.label == plan["label"] if plan.get("label") else m.category in plan["of"]


def _target(p: Picture, plan: dict) -> float:
    since = parse(plan["since"])
    return max(0.0, plan["amount"] - sum(m.amount for m in p.moves if m.kind == "saving" and m.at > since))


def _ahead(p: Picture, plan: dict) -> tuple[Outlook, datetime | None]:
    if not plan.get("dated"):
        return p.ahead, None
    until = parse(plan["until"]).astimezone(p.tz)
    return p.outlook(until), until


def _goal_closed(data: dict, plan: dict, target: float, money: float) -> str:
    reached = money >= target - 0.5
    data["streak"] = data.get("streak", 0) + 1 if reached else 0
    _end(data, _name(plan))
    text = f"Querías llegar con *{usd(target)}* y llegaste con *{usd(round(max(0, money)))}*"
    if not reached:
        return f"{text}: faltaron {usd(round(target - max(0, money)))}."
    again = f", y van {data['streak']} veces seguidas" if data["streak"] > 1 else ""
    return f"{text}. Lo lograste{again}."


def follow(p: Picture, data: dict, moves: list[Move]) -> list[str]:
    said = []
    for name, plan in [*data.get("plans", {}).items()]:
        kind = plan["kind"]
        if kind == "goal" and not plan.get("dated") and p.payday and p.balance is not None and any(m.kind == "in" and m.at == p.payday.last for m in moves):
            said.append(_goal_closed(data, plan, _target(p, plan), p.balance + p.wallet - sum(m.effect for m in moves)))
        elif kind == "goal":
            said += _on_track(p, plan)
        elif kind == "limit" and any(p.is_spend(m) and _counts(plan, m) for m in moves) and p.now < parse(plan["until"]):
            said.append(_limit_now(p, plan))
        elif kind == "drop" and any(m.kind == "spend" and m.label == plan["label"] for m in moves):
            coming = next((f.next for f in p.fixed if f.label == plan["label"]), p.now + MONTH)
            plan.update(due=iso(coming), since=iso(p.now), check=iso(coming + CHARGED_BY))
            said.append(f"Querías dejar {plan['label']} y te volvió a cobrar. Cancélalo en su app antes del {short_date(coming)}.")
        elif kind == "claim" and any(m.kind == "refund" and m.amount == plan["amount"] and m.label in (plan["label"], "Reverso")
                                     for m in moves):
            _end(data, name, True)
            said.append(f"Es el cobro doble de {plan['label']}: tu reclamo salió.")
        elif kind == "owed":
            split = next((s for s in p.splits if s.buy.id == plan["id"]), None)
            missing = split.missing if split else plan["missing"]
            if missing < plan["missing"]:
                plan["missing"] = missing
                said.append(f"Ya te pagaron todos en {plan['label']}." if not missing else
                            f"En {plan['label']} falta{'' if missing == 1 else 'n'} {count(missing, 'persona', 'personas')}.")
                if not missing:
                    _end(data, name, True)
    return said


def _on_track(p: Picture, plan: dict) -> list[str]:
    ahead, date = _ahead(p, plan)
    if ahead.leftover is None or p.balance is None or p.balance < 0 or p.hides_forecast or iso(ahead.until) != plan["until"]:
        return []
    target = _target(p, plan)
    ok = ahead.leftover >= target
    if ok == plan["ok"]:
        return []
    plan["ok"] = ok
    if ok:
        return [f"Otra vez llegas {_by(p, date)} con los *{usd(target)}* que apartaste."]
    per_day = int((ahead.free - target) / ahead.days)
    if per_day < 1:
        return [f"Ya no alcanza para los {usd(target)} que apartaste, ni sin gastar más."]
    return [f"A este paso no llegas con los {usd(target)} que apartaste: serían *{some(max(0, ahead.leftover))}*.\n"
            f"Para lograrlo, gasta hasta *{usd(per_day)} al día*."]


def _limit_now(p: Picture, plan: dict) -> str:
    used, until = _used(p, plan), _day(parse(plan["until"]).astimezone(p.tz))
    if "times" in plan:
        return f"Van *{int(used)} de {plan['times']}* {_measure(plan)}, hasta el {until}."
    left = round(plan["amount"] - used, 2)
    if left < 0:
        return f"Pasaste tu tope de {usd(plan['amount'])} {_measure(plan)} por *{usd(-left)}*."
    return f"De tu tope {_measure(plan)} te quedan *{usd(left)}* hasta el {until}."


def waiting(data: dict, now: datetime) -> bool:
    return any((parse(plan.get("check")) or now + DAY) <= now for plan in data.get("plans", {}).values())


def check(p: Picture, data: dict, now: datetime) -> tuple[list[str], list[Idea]]:
    said, ideas = [], []
    for name, plan in [*data.get("plans", {}).items()]:
        if (parse(plan.get("check")) or now + DAY) > now:
            continue
        kind, plan["check"] = plan["kind"], ""
        if kind == "goal":
            if p.balance is None:
                _end(data, name)
            else:
                said.append(_goal_closed(data, plan, _target(p, plan), p.balance + p.wallet))
        elif kind == "limit":
            used = _used(p, plan)
            _end(data, name)
            said.append(_limit_closed(plan, used))
        elif kind == "drop":
            _end(data, name, True)
            said.append(f"{plan['label']} ya no te cobró: son *{usd(plan['amount'])}* al mes que te quedas, "
                        f"{usd(round(12 * plan['amount']))} al año.")
        elif kind == "owed":
            split = next((s for s in p.splits if s.buy.id == plan["id"]), None)
            if split and (idea := owed(p, split, again=True)):
                ideas.append(idea)
        elif kind == "claim":
            ideas.append(Idea(f"claim:{plan['id']}", f"Van 15 días y {plan['label']} no te devuelve los {usd(plan['amount'])} del cobro "
                              "doble. ¿Insistimos?", [("Sí, dame el reclamo", {"plan": {**plan, "check": iso(now + STILL_CLAIMED)}}),
                                                      ("Ya está resuelto", _no(said="Listo, dejo de revisarlo."))]))
    return said, ideas


def _limit_closed(plan: dict, used: float) -> str:
    if "times" in plan:
        ending = "Lo lograste" if used <= plan["times"] else f"Tu tope era {plan['times']}"
        return f"En 30 días pagaste {count(int(used), 'vez', 'veces')} {_measure(plan)}; antes, {plan['usual']}. {ending}."
    extra = round(used - plan["amount"], 2)
    ending = "Lo lograste" if extra <= 0 else f"Te pasaste por {usd(extra)}"
    return f"Cerró tu tope de {usd(plan['amount'])} {_measure(plan)}: gastaste *{usd(used)}*. {ending}."


def progress(p: Picture, data: dict) -> list[str]:
    lines = []
    for plan in data.get("plans", {}).values():
        kind = plan["kind"]
        if kind == "goal":
            ahead, date = _ahead(p, plan)
            now = f", a este paso llegas con {usd(round(max(0, ahead.leftover)))}" \
                if ahead.leftover is not None and not p.hides_forecast else ""
            lines.append(f"• Apartar {usd(_target(p, plan))}{f' hasta el {_day(date)}' if date else ''}{now}.")
        elif kind == "limit":
            used = _used(p, plan)
            top = f"{int(used)} de {count(plan['times'], 'vez', 'veces')}" if "times" in plan else f"{usd(used)} de {usd(plan['amount'])}"
            where = _measure(plan)[3:]
            lines.append(f"• {where[0].upper()}{where[1:]}: {top}, hasta el {_day(parse(plan['until']).astimezone(p.tz))}.")
        elif kind == "drop":
            lines.append(f"• Dejar {plan['label']}: cobra el {short_date(parse(plan['due']).astimezone(p.tz))}.")
        elif kind == "claim":
            lines.append(f"• Reclamo por {plan['label']}: faltan {usd(plan['amount'])}.")
        else:
            lines.append(f"• {plan['label']}: te deben {usd(plan['amount'] * plan['missing'])}.")
    return lines


def asked_goal(p: Picture, amount: float, until: datetime | None = None) -> tuple[dict | None, str]:
    if p.balance is None or p.leftover is None:
        return None, "Para eso necesito tu saldo. Dime cuánto tienes en el banco."
    ahead = p.outlook(until) if until else p.ahead
    if ahead.free - amount < ahead.days:
        return None, f"No alcanza para apartar {usd(amount)}: hasta entonces tienes {usd(round(max(0, ahead.free)))} para todo."
    plan = {**_goal(p, amount)["plan"], "ok": ahead.leftover >= amount}
    if until:
        plan.update(until=iso(until), check=iso(until + CLOSES), dated=True)
    return plan, accepted(p, plan)[0] + ("" if plan["ok"] else f"\nAl ritmo de ahora gastas {usd(round(p.everyday))} al día.")


def asked_limit(p: Picture, amount: float, category: str = "", label: str = "", until: datetime | None = None) -> tuple[dict, str]:
    until = until or month_start(month_start(p.now) + 32 * DAY)
    over = {"of": [category]} if category else {"label": label}
    plan = _limit(p, until, 0, amount=amount, **over)["plan"]
    plan["since"] = iso(month_start(p.now) - timedelta(seconds=1))
    return plan, f"{accepted(p, plan)[0]}\nEste mes llevas *{usd(_used(p, plan))}*."


def asked_drop(p: Picture, label: str) -> tuple[dict | None, str]:
    fixed = next((f for f in p.fixed if f.label == label), None)
    if not fixed:
        return None, f"No veo que {label} te cobre cada mes."
    plan = _drop(label, fixed.amount, fixed.next if fixed.next > p.now else p.now + MONTH, p.now)
    return plan, accepted(p, plan)[0]


def move_payday(p: Picture, data: dict) -> None:
    if plan := data.get("plans", {}).get("goal"):
        plan.update(until=iso(p.until), check=iso(p.until + CLOSES))


def together(data: dict, message: str, key: str, text: str) -> str:
    turn = data.get("turn") or {}
    said = {**(turn["said"] if message and turn.get("message") == message else {}), key: text}
    data["turn"] = {"message": message, "said": said}
    if len(said) == 1:
        return text
    lines = (each.removeprefix("Listo, ").removeprefix("Listo. ").replace("\n", " ") for each in said.values())
    return "\n".join(["Esto quedó:", *(f"• {line[0].upper()}{line[1:]}" for line in lines)])


def quit_plan(data: dict, called) -> str:
    names = [name for name, plan in data.get("plans", {}).items() if called(
        "meta apartar ahorro" if plan["kind"] == "goal" else plan.get("label") or " ".join(plan.get("of", [])))]
    for name in names:
        _end(data, name, True)
    return "Listo, dejo de seguir eso." if names else "No estoy siguiendo nada con ese nombre."
