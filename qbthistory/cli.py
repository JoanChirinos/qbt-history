"""The command line."""
import argparse
import json
import logging
import os
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

from .autostart import install_startup
from .backup import backup_folder, backup_forever, make_backup, restore
from .client import QBittorrent
from .live import Live, poll_forever
from .process import start_hidden, stop_running
from .server import Server, make_handler
from .settings import data_folder, settings
from .storage import connect, set_up

log = logging.getLogger("qbt_history")


def main():
    p = argparse.ArgumentParser(description="Per-torrent history for qBittorrent")
    p.add_argument("--url", default="http://127.0.0.1:8080", help="qBittorrent Web UI address")
    p.add_argument("--port", type=int, default=os.environ.get("QBT_HISTORY_PORT") or 8787,
                   help="port for the charts page (default: $QBT_HISTORY_PORT, or 8787)")
    p.add_argument("--db", type=Path, default=data_folder() / "qbt_history.db",
                   help="where the database is kept (default: %(default)s)")
    p.add_argument("--install-startup", action="store_true",
                   help="start hidden now, and at every logon")
    p.add_argument("--stop", action="store_true", help="stop the running copy")
    p.add_argument("--restart", action="store_true", help="stop it, then start it hidden")
    p.add_argument("--backup-to", metavar="FOLDER", help="where the daily backups go")
    p.add_argument("--backup", action="store_true", help="make a backup now")
    p.add_argument("--backup-accept", action="store_true",
                   help="missing history was removed on purpose: carry on from here")
    p.add_argument("--restore", nargs="?", const="newest", metavar="FILE",
                   help="bring back a backup (the newest one, unless you name a file)")
    args = p.parse_args()
    args.db.parent.mkdir(parents=True, exist_ok=True)
    run_file = args.db.with_suffix(".run")
    if args.backup_to:
        folder = Path(args.backup_to).resolve()
        settings(args.db, backup_to=str(folder))
        print(f"Backups will go to {folder}")
    if args.backup or args.backup_accept:
        folder = backup_folder(args.db)
        if not folder:
            sys.exit("Choose a folder first: --backup-to FOLDER")
        if not args.db.exists():
            sys.exit(f"There's no database at {args.db}")
        try:
            print(f"Backed up to {make_backup(args.db, folder, not args.backup_accept)}")
            problem = settings(args.db).get("backup_problem")
            if problem:
                print("But something is wrong, so old backups won't be deleted:")
                for line in problem.get("lost") or problem["unreadable"]:
                    print(f"  {'missing' if 'lost' in problem else 'unreadable'}: {line}")
                if "good" in problem:
                    print(f"  The last backup that has it all: {problem['good']}")
        except (OSError, RuntimeError, sqlite3.Error) as e:
            sys.exit(f"Backup failed: {e}")
    if args.restore:
        return restore(args, run_file)
    if (args.backup or args.backup_to or args.backup_accept) and not args.restart:
        return
    if args.install_startup:
        install_startup(args)
    if args.stop or args.restart or args.install_startup:
        stop_running(run_file)
        if not args.stop:
            start_hidden(args, run_file)
        return

    # pythonw has no console, so also log to a file.
    handlers = [logging.FileHandler(args.db.with_suffix(".log"), encoding="utf-8")]
    if sys.stderr:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    live, stop, token = Live(), threading.Event(), secrets.token_hex(16)
    try:
        server = Server(("127.0.0.1", args.port), make_handler(
            args.db, args.port, live, token,
            lambda: threading.Thread(target=lambda: server.shutdown()).start()))
    except OSError as e:
        log.error("Can't use port %s; is another copy already running? (%s)", args.port, e)
        sys.exit(1)
    with closing(connect(args.db)) as db:
        set_up(db)
        live.load(db, time.time())
    client = QBittorrent(args.url, os.environ.get("QBT_USER"), os.environ.get("QBT_PASS"),
                         os.environ.get("QBT_API_KEY"))
    poller = threading.Thread(target=poll_forever, daemon=True,
                              args=(client, args.db, live, stop))
    poller.start()
    threading.Thread(target=backup_forever, args=(args.db, stop), daemon=True).start()
    run_file.write_text(json.dumps({"port": args.port, "token": token, "pid": os.getpid()}),
                        encoding="utf-8")
    log.info("Charts: http://127.0.0.1:%s  (Ctrl+C to stop)", args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    stop.set()
    poller.join(25)  # lets it save the last minute
    server.server_close()
    run_file.unlink(missing_ok=True)
    log.info("Stopped")
