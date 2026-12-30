"""Where things are kept, and the few choices that are remembered."""
import json
import os
import sys
from pathlib import Path


def data_folder():
    """Where the database lives: away from the code, in the usual place for each system."""
    home = Path.home()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
    elif sys.platform == "darwin":
        base = home / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    return base / "qbt-history"


def settings_file(db_path):
    return db_path.with_name("qbt_settings.json")


def settings(db_path, **changes):
    """Read the settings, after making any changes given. None removes one."""
    path = settings_file(db_path)
    try:
        now = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        now = {}
    if changes:
        now = {k: v for k, v in {**now, **changes}.items() if v is not None}
        part = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        part.write_text(json.dumps(now, indent=2), encoding="utf-8")
        os.replace(part, path)
    return now
