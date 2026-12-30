"""Starting by itself when you log on."""
import os
import sys
from pathlib import Path

from .process import ENTRY, windowless_python


def install_startup(args):
    if not os.environ.get("APPDATA"):
        sys.exit("--install-startup only works on Windows so far.")
    folder = Path(os.environ["APPDATA"], "Microsoft/Windows/Start Menu/Programs/Startup")
    exe = windowless_python()
    target = folder / "qbt_history.bat"
    target.write_text(
        "@echo off\nchcp 65001 >nul\n"
        f'start "" "{exe}" "{ENTRY}" --url "{args.url}" '
        f'--port {args.port} --db "{args.db.resolve()}"\n',
        encoding="utf-8")
    print(f"Will start at logon. To undo, delete:\n  {target}")
