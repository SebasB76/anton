"""`python3 -m anton.setup`: makes $HERMES_HOME Anton's, on every container start (deploy/cont-init.sh) and in the
E2E. It installs the plugin, the personality and the skill, writes the keys of config.yaml and .env that Anton owns
(leaving the rest as Hermes keeps it), puts the bridge patch next to Hermes' bridge.js, and sets up the `builder`
profile that programs Anton when the captain asks."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

try:
    import hermes_yaml as yaml  # Hermes' own YAML policy; its image has no PyYAML
except ImportError:  # the E2E runs setup outside Hermes
    import yaml

from . import settings

TOOLSETS = ["anton", "web", "skills", "delegation", "cronjob", "vision"]
BLOCKED = ["terminal", "file", "code_execution", "memory", "session_search", "browser", "clarify"]
BUILDER_TOOLSETS = ["terminal", "file", "web", "code_execution", "todo"]
MENTION = r"(?<![\w@])@?anton\b"
BRIDGE_FILES = ("anton-bridge.js", "url_button.js", "groups.js")


def _merge(base: dict, extra: dict) -> dict:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def _write_config(path: Path, managed: dict) -> None:
    current = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    merged = _merge(current if isinstance(current, dict) else {}, managed)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(merged, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _write_env(path: Path, values: dict) -> None:
    lines = [ln for ln in (path.read_text(encoding="utf-8").splitlines() if path.exists() else [])
             if ln.split("=", 1)[0] not in values]
    path.write_text("\n".join([*lines, *(f"{k}={v}" for k, v in values.items())]) + "\n", encoding="utf-8")
    path.chmod(0o600)


def _model() -> dict:
    return {"provider": os.environ.get("ANTON_PROVIDER") or "deepseek",
            "default": os.environ.get("ANTON_MODEL") or "deepseek-chat"}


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


def main() -> int:
    home = settings.home()
    plugin = home / "plugins" / "anton"
    shutil.rmtree(plugin, ignore_errors=True)
    shutil.copytree(settings.PACKAGE, plugin, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(settings.PACKAGE / "soul" / "SOUL.md", home / "SOUL.md")
    (home / "skills" / "anton").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(settings.PACKAGE / "soul" / "SKILL.md", home / "skills" / "anton" / "SKILL.md")

    whatsapp = {"reply_prefix": "", "unauthorized_dm_behavior": "ignore", "mention_patterns": [MENTION],
                "bridge_port": int(os.environ.get("ANTON_BRIDGE_PORT") or 3000)}
    script = bridge(home)
    if script:
        whatsapp["bridge_script"] = script
    _write_config(home / "config.yaml", {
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
        "display": {"suppress_warning_notifications": True, "busy_ack_enabled": False,
                    "platforms": {"whatsapp": {"tool_progress": "off", "busy_ack_detail": False}}},
        "stt": {"language": "es"},
        "onboarding": {"profile_build": "off"},
        "whatsapp": whatsapp,
        "plugins": {"enabled": ["anton"], "entries": {"anton": {"allow_gateway_injection": True}}},
    })
    env = {"WHATSAPP_MODE": "bot", "WHATSAPP_ALLOW_ALL_USERS": "true", "WHATSAPP_GROUP_POLICY": "open",
           "WHATSAPP_REQUIRE_MENTION": "true",
           # Without a home channel Hermes tells whoever writes first to run /sethome: nobody in a group should read that.
           "WHATSAPP_HOME_CHANNEL": settings.captain() or "none"}
    if (settings.whatsapp_session() / "creds.json").exists():  # unpaired, the gateway would wait on a bridge forever
        env["WHATSAPP_ENABLED"] = "true"
    _write_env(home / ".env", env)

    builder = home / "profiles" / "builder"
    builder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(settings.PACKAGE / "soul" / "BUILDER.md", builder / "SOUL.md")
    _write_config(builder / "config.yaml", {"model": _model(), "timezone": str(settings.tz()),
                                            "platform_toolsets": {"cli": BUILDER_TOOLSETS},
                                            "onboarding": {"profile_build": "off"}})
    print(f"[anton] listo en {home} (WhatsApp {'vinculado' if 'WHATSAPP_ENABLED' in env else 'sin vincular'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
