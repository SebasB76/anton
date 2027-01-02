"""`python3 -m anton.setup`: makes $HERMES_HOME Anton's, on every container start (deploy/cont-init.sh) and in the
E2E. It installs the plugin, the personality and the skill, writes the keys of config.yaml and .env that Anton owns
(leaving the rest as Hermes keeps it) and puts the bridge patch next to Hermes' bridge.js.

A home that served something else before (Vinci's volume, with the same WhatsApp number already linked) is adopted
once: everything in it but WhatsApp's session and Hermes' own runtime moves untouched to legacy-<date>/, so nothing
of the old bot runs (profiles, crons, plugins, personality, its conversations) and nothing of it is deleted."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

try:
    import hermes_yaml as yaml  # Hermes' own YAML policy; its image has no PyYAML
except ImportError:  # the E2E runs setup outside Hermes
    import yaml

from . import settings

TOOLSETS = ["anton", "web", "skills", "delegation", "cronjob", "vision"]
BLOCKED = ["terminal", "file", "code_execution", "memory", "session_search", "browser", "clarify"]
MENTION = r"(?<![\w@])@?anton\b"
BRIDGE_FILES = ("anton-bridge.js", "long_poll.js", "url_button.js", "groups.js", "profile.js", "moderation.js")
# What adopting a home leaves in place: Anton's own folder, WhatsApp's linked session, the bridge Hermes runs, and
# Hermes' runtime (its installed environment and identity, the shell's dotfiles).
KEEP = {"anton", "platforms", "scripts", "installs", "install_id", ".install_id.lock", ".local", ".bashrc", ".profile",
        ".bash_logout"}


def adopt(home: Path) -> Path | None:
    """The first time Anton starts on a home some other bot used, its things move to legacy-<date>/. Returns where."""
    marker = home / "anton" / "home.json"
    if marker.exists():
        return None
    profiles = [p for p in (home / "profiles").glob("*") if p.is_dir()]
    plugins = [p for p in (home / "plugins").glob("*") if p.is_dir() and p.name != "anton"]
    legacy = None
    # Vinci left vinci/ and its profiles; Comadre over Vinci left comadre/, vinci-archivo/ and its plugin.
    if profiles or plugins or any((home / name).exists() for name in ("vinci", "vinci-archivo", "comadre")):
        legacy = home / f"legacy-{datetime.now():%Y%m%d-%H%M%S}"
        legacy.mkdir(mode=0o700)
        for item in home.iterdir():
            if item.name not in KEEP and not item.name.startswith("legacy-"):
                os.replace(item, legacy / item.name)
        for item in (home / "platforms").glob("*"):  # Telegram's or any other platform's state goes too
            if item.name != "whatsapp":
                (legacy / "platforms").mkdir(exist_ok=True)
                os.replace(item, legacy / "platforms" / item.name)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"since": datetime.now().isoformat(timespec="seconds"),
                                  "legacy": str(legacy) if legacy else None}), encoding="utf-8")
    return legacy


def _merge(base: dict, extra: dict) -> dict:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def write_config(path: Path, managed: dict) -> None:
    current = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    merged = _merge(current if isinstance(current, dict) else {}, managed)
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_name(f"{path.name}.new")
    fresh.write_text(yaml.safe_dump(merged, allow_unicode=True, sort_keys=False), encoding="utf-8")
    if path.exists():
        shutil.copymode(path, fresh)
    os.replace(fresh, path)


def write_env(path: Path, values: dict, drop: tuple = ()) -> None:
    lines = [ln for ln in (path.read_text(encoding="utf-8").splitlines() if path.exists() else [])
             if ln.split("=", 1)[0] not in {*values, *drop}]
    path.write_text("\n".join([*lines, *(f"{k}={v}" for k, v in values.items())]) + "\n", encoding="utf-8")
    path.chmod(0o600)


def _model() -> dict:
    return {"provider": os.environ.get("ANTON_PROVIDER") or "deepseek",
            "default": os.environ.get("ANTON_MODEL") or "deepseek-flash"}


def bridge(home: Path) -> str | None:
    """The bridge patch next to Hermes' bridge.js; returns the script Hermes should start, or None without a bridge."""
    if os.environ.get("ANTON_BRIDGE_SCRIPT"):  # the E2E's stand-in bridge
        return os.environ["ANTON_BRIDGE_SCRIPT"]
    folder = Path(os.environ.get("ANTON_BRIDGE_DIR") or home / "scripts" / "whatsapp-bridge")
    if not (folder / "bridge.js").exists():
        return None
    for name in BRIDGE_FILES:
        shutil.copyfile(settings.PACKAGE / "bridge" / name, folder / name)
    return str(folder / "anton-bridge.js")


def refresh_open_conversations(home: Path) -> None:
    state = home / "state.db"
    if not state.exists():
        return
    with closing(sqlite3.connect(state, timeout=30)) as db, db:
        db.execute("UPDATE sessions SET system_prompt = NULL, system_prompt_hash = NULL, tool_names = NULL")


def main() -> int:
    home = settings.home()
    legacy = adopt(home)
    if legacy:
        print(f"[anton] lo que había en {home} quedó apartado en {legacy}")
    shutil.rmtree(home / "hook_outputs", ignore_errors=True)
    plugin = home / "plugins" / "anton"
    shutil.rmtree(plugin, ignore_errors=True)
    shutil.copytree(settings.PACKAGE, plugin, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(settings.PACKAGE / "soul" / "SOUL.md", home / "SOUL.md")
    skill = home / "skills" / "anton"
    shutil.copytree(settings.PACKAGE / "soul" / "assets", skill / "assets", dirs_exist_ok=True)
    shutil.copyfile(settings.PACKAGE / "soul" / "SKILL.md", skill / "SKILL.md")

    # Unpaired, the gateway would wait on a bridge forever. Only an explicit `enabled` here turns WhatsApp off:
    # WHATSAPP_ENABLED=false in .env loses to Hermes' plugin pass, which enables it again from the keys below.
    whatsapp = {"enabled": settings.whatsapp_linked(), "reply_prefix": "",
                "unauthorized_dm_behavior": "ignore", "mention_patterns": [MENTION],
                "text_batch_delay_seconds": 0,
                "bridge_port": int(os.environ.get("ANTON_BRIDGE_PORT") or 3000)}
    script = bridge(home)
    if script:
        whatsapp["bridge_script"] = script
    write_config(home / "config.yaml", {
        "model": _model(),
        "timezone": str(settings.tz()),
        "group_sessions_per_user": False,  # one conversation per group, whoever writes
        "platform_toolsets": {"whatsapp": TOOLSETS, "cron": [t for t in TOOLSETS if t != "delegation"]},
        "agent": {"disabled_toolsets": BLOCKED},
        "tools": {"tool_search": {"enabled": "off"}},
        "skills": {"auto_load": ["anton"], "project_discovery": False},
        "unauthorized_dm_behavior": "ignore",
        "gateway": {"message_timestamps": {"enabled": True}},
        # Hermes' notices are English and for an operator: in a group everyone would read them.
        "display": {"language": "es", "suppress_warning_notifications": True, "busy_ack_enabled": False,
                    "platforms": {"whatsapp": {"tool_progress": "off", "busy_ack_detail": False,
                                               "interim_assistant_messages": False}}},
        "auxiliary": {"background_review": {"enabled": False}},
        "approvals": {"destructive_slash_confirm": False},
        "curator": {"enabled": False},
        "cron": {"wrap_response": False},
        "hooks": {"output_spill": {"max_chars": 40_000}},
        "stt": {"enabled": False, "echo_transcripts": False},
        "onboarding": {"profile_build": "off"},
        "whatsapp": whatsapp,
        "plugins": {"enabled": ["anton"], "entries": {"anton": {"allow_gateway_injection": True}}},
    })
    env = {"WHATSAPP_MODE": "bot", "WHATSAPP_ALLOW_ALL_USERS": "true", "WHATSAPP_GROUP_POLICY": "open",
           "WHATSAPP_REQUIRE_MENTION": "true",
           # Without a home channel Hermes tells whoever writes first to run /sethome: nobody in a group should read that.
           "WHATSAPP_HOME_CHANNEL": settings.captain() or "none"}
    write_env(home / ".env", env, drop=("WHATSAPP_ENABLED",))
    refresh_open_conversations(home)
    print(f"[anton] listo en {home} (WhatsApp {'vinculado' if whatsapp['enabled'] else 'sin vincular'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
