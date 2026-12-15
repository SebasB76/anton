"""Everything Anton reads from its environment. Hermes runs the plugin inside the gateway, whose HERMES_HOME is
Anton's whole state: Hermes' own files, Anton's database (anton/anton.db) and WhatsApp's session."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

PACKAGE = Path(__file__).resolve().parent


def home() -> Path:
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def data() -> Path:
    folder = home() / "anton"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def builder_home() -> Path:
    return data() / "builder-home"


def whatsapp_session() -> Path:
    return home() / "platforms" / "whatsapp" / "session"


def whatsapp_linked() -> bool:
    try:
        return bool(json.loads((whatsapp_session() / "creds.json").read_text(encoding="utf-8")).get("me"))
    except (OSError, ValueError, AttributeError):
        return False


def tz() -> ZoneInfo:
    return ZoneInfo(os.environ.get("ANTON_TZ") or "America/Guayaquil")


def captain() -> str:
    """The one number that may ask Anton to program itself and use Hermes' slash commands."""
    return "".join(c for c in os.environ.get("ANTON_CAPTAIN", "") if c.isdigit())


def public_url() -> str:
    """Where Coolify publishes Anton's web server (https://…): its pages and what they save come back here."""
    return os.environ.get("ANTON_PUBLIC_URL", "").rstrip("/")


def port() -> int:
    return int(os.environ.get("ANTON_PORT") or 8080)


def bridge() -> str:
    return os.environ.get("ANTON_BRIDGE") or f"http://127.0.0.1:{os.environ.get('ANTON_BRIDGE_PORT') or 3000}"


def admin_key_hash() -> str:
    """The SHA-256 (hex) of the admin key: only the hash lives in the deploy's variables, the key stays with whoever
    calls /admin/*."""
    return os.environ.get("ANTON_ADMIN_KEY_SHA256", "").strip().lower()


def github_token() -> str:
    return os.environ.get("GITHUB_TOKEN", "").strip()


def repo() -> str:
    return os.environ.get("ANTON_REPO") or "SebasB76/anton"


def seconds(name: str, default: float) -> timedelta:
    # Only the E2E shortens these: a round after 10 quiet minutes cannot wait in a test.
    return timedelta(seconds=float(os.environ.get(name) or default))


def now() -> datetime:
    shift = home() / "anton" / "clock-shift"
    return datetime.now(timezone.utc) + timedelta(seconds=float(shift.read_text()) if shift.is_file() else 0)
