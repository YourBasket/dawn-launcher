"""Where things live on disk, and the launcher's settings."""
import json
import os
import sys
from pathlib import Path

APP_NAME = "Dawn Launcher"
DEFAULTS = {"folder": "", "api_key": "", "auto_update": True}


def _renamed(base: Path, before: str, after: str) -> Path:
    """Carry over games installed before the launcher was renamed."""
    old, new = base / before, base / after
    if old.is_dir() and not new.exists():
        try:
            old.rename(new)
        except OSError:
            return old
    return new


def data_dir() -> Path:
    override = os.environ.get("GAME_LAUNCHER_HOME")
    if override:
        path = Path(override)
    elif sys.platform == "win32":
        path = _renamed(Path(os.environ["LOCALAPPDATA"]), "GameLauncher", "DawnLauncher")
    else:
        path = _renamed(Path.home() / ".local" / "share", "game-launcher", "dawn-launcher")
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, value: dict) -> None:
    """Write through a temp file so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, indent=2), encoding="utf-8")
    os.replace(temp, path)


def built_in() -> dict:
    """config.json is built into the .exe, so players never see the setup screen."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return read_json(root / "config.json")


def load_settings() -> dict:
    # Anything saved in the Settings window wins over what's built in.
    saved = read_json(data_dir() / "settings.json")
    merged = dict(DEFAULTS)
    for source in (built_in(), saved):
        merged.update({k: v for k, v in source.items() if k in DEFAULTS and v != ""})
    return merged


def save_settings(settings: dict) -> None:
    # Only keep what differs, so a later build can still change the built-in values.
    given = built_in()
    write_json(data_dir() / "settings.json", {k: v for k, v in settings.items() if given.get(k) != v})
