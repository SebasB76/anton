"""Everything Anton reads from its environment. Hermes runs the plugin inside the gateway, whose HERMES_HOME is
Anton's whole state: Hermes' own files, Anton's database (anton/anton.db) and WhatsApp's session."""

from __future__ import annotations

import json
import os
import sys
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


def whatsapp_session() -> Path:
    return home() / "platforms" / "whatsapp" / "session"


def _own_account() -> dict:
    try:
        return json.loads((whatsapp_session() / "creds.json").read_text(encoding="utf-8")).get("me") or {}
    except (OSError, ValueError, AttributeError):
        return {}


def whatsapp_linked() -> bool:
    return bool(_own_account())


def own_number() -> str:
    number = str(_own_account().get("id") or "").split("@")[0].split(":")[0]
    return number if number.isdigit() else ""


def tz() -> ZoneInfo:
    return ZoneInfo(os.environ.get("ANTON_TZ") or "America/Guayaquil")


def captain() -> str:
    """The one number that may use Hermes' slash commands."""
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


def agent_callback() -> str:
    return os.environ.get("ANTON_AGENT_CALLBACK") or f"{public_url()}/agent/callback"


def x_api(default: str) -> str:
    return (os.environ.get("ANTON_X_API") or default).rstrip("/")


def github_token() -> str:
    return os.environ.get("ANTON_GITHUB_TOKEN", "").strip()


def github_api(default: str) -> str:
    return (os.environ.get("ANTON_GITHUB_API") or default).rstrip("/")


def groq_key() -> str:
    return os.environ.get("GROQ_API_KEY", "").strip()


def groq_api(default: str) -> str:
    return (os.environ.get("ANTON_GROQ_API") or default).rstrip("/")


def whisper_provider() -> str:
    return os.environ.get("WHISPER_PROVIDER", "").strip().lower() or "auto"


def whisper_model() -> str:
    return os.environ.get("WHISPER_MODEL", "").strip() or "small"


def whisper_python() -> str:
    return os.environ.get("ANTON_WHISPER_PYTHON") or sys.executable


def seconds(name: str, default: float) -> timedelta:
    # Only the E2E shortens these: a round after 10 quiet minutes cannot wait in a test.
    return timedelta(seconds=float(os.environ.get(name) or default))


def now() -> datetime:
    shift = home() / "anton" / "clock-shift"
    return datetime.now(timezone.utc) + timedelta(seconds=float(shift.read_text()) if shift.is_file() else 0)
