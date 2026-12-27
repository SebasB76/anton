from __future__ import annotations

from datetime import datetime

from .money import CASH, Picture, midnight
from .store import MONTHS

WHERE = {"Supermercado": "en el súper", "Comida fuera": "en comida", "Café y snacks": "en cafés y snacks",
         "Transporte": "en transporte", "Universidad": "en la U", "Suscripciones": "en suscripciones",
         "Salud": "en salud", "Ocio": "en salidas", "Compras": "en compras", "Casa": "en la casa",
         "Celular e internet": "en celular e internet", "Transferencias": "en transferencias",
         "Otros": "en otros gastos", CASH: "en efectivo"}


def usd(value: float) -> str:
    value = round(value, 2)
    shown = f"{abs(value):,.0f}" if float(value).is_integer() else f"{abs(value):,.2f}"
    return f"{'-' if value < 0 else ''}${shown}"


def some(value: float) -> str:
    return f"unos {usd(round(value))}"


def count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def listed(items: list[str]) -> str:
    return " y ".join(filter(None, [", ".join(items[:-1]), items[-1]])) if items else ""


def short_date(at: datetime) -> str:
    return f"{at.day} {MONTHS[at.month - 1][:3]}"


def month_name(at: datetime) -> str:
    return MONTHS[at.month - 1]


def payday_name(p: Picture) -> str:
    return f"{p.payday.name} del {p.until.day}"


def early(p: Picture) -> str:
    days = max(1, (midnight(p.until) - midnight(p.runs_out)).days)
    return f"{count(days, 'día', 'días')} antes del {p.payday.name}"
