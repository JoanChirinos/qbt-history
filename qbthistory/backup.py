"""Daily backups, checking that nothing went missing, and restoring."""
import datetime as dt
import gzip
import hashlib
import logging
import os
import re
import shutil
import sqlite3
import sys
import time
import zlib
from contextlib import closing
from pathlib import Path

from .process import start_hidden, stop_running
from .settings import settings
from .storage import connect, meta_of, set_meta

log = logging.getLogger("qbt_history")
BACKUP_NAME = re.compile(r"qbt_history (\d{4}-\d{2}-\d{2})( \d{6})?\.db\.gz")
KEEP_NEWEST = 30  # plus the newest from every month, forever
backup_status = {"folder": None, "last": None, "error": None, "since": None, "problem": None}
# History only grows, so a new copy must have at least this much for every day in the old one.
GROWS = [
    ("hourly totals", "traffic_hourly",
     "SELECT ts / 86400, COUNT(*), SUM(up), SUM(down) FROM {0}.traffic_hourly GROUP BY 1"),
    ("5-minute totals", "traffic_5min",
     "SELECT ts / 86400, COUNT(*), SUM(up), SUM(down) FROM {0}.traffic_5min GROUP BY 1"),
    ("2-second readings", "readings_packed",  # readings move from recent to packed
     """SELECT hour / 86400, COUNT(*) FROM (
          SELECT hour, torrent_id FROM {0}.readings_packed UNION
          SELECT ts / 3600 * 3600, torrent_id FROM {0}.readings_recent) GROUP BY 1"""),
    ("packed readings", "readings_packed",
     """SELECT hour / 86400, SUM(IFNULL(LENGTH(up), 0) + IFNULL(LENGTH(down), 0))
        FROM {0}.readings_packed GROUP BY 1"""),
    ("seeder and downloader counts", "swarm",
     "SELECT ts / 86400, COUNT(*) FROM {0}.swarm GROUP BY 1"),
    ("recording times", "watched",
     "SELECT NULL, SUM(stop - start), -MIN(start) FROM {0}.watched"),
    ("all-time totals", "all_time", "SELECT ts / 86400, COUNT(*) FROM {0}.all_time GROUP BY 1"),
]


def backup_folder(db_path):
    where = settings(db_path).get("backup_to")
    return Path(where) if where else None


def check_database(path):
    with closing(sqlite3.connect(path)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("the copy is damaged")
        db.execute("SELECT COUNT(*) FROM torrents").fetchone()


def digest(stream):
    h = hashlib.sha256()
    while chunk := stream.read(1 << 20):
        h.update(chunk)
    return h.digest()


def backups_in(folder):
    """Our own backups, newest first. Anything else in the folder is never touched."""
    return sorted((f for f in folder.iterdir() if BACKUP_NAME.fullmatch(f.name)),
                  key=lambda f: BACKUP_NAME.fullmatch(f.name).groups(""), reverse=True)


def unpack_backup(source, work):
    with gzip.open(source, "rb") as a, open(work, "wb") as b:
        shutil.copyfileobj(a, b, 1 << 20)
    check_database(work)


def missing_from(new, old):
    """What the older database has that the newer one doesn't, in words. Empty is good."""
    lost = []
    with closing(sqlite3.connect(new)) as db:
        db.execute("ATTACH ? AS old", (str(old),))
        tables = {name: {r[0] for r in db.execute(f"SELECT name FROM {name}.sqlite_master")}
                  for name in ("main", "old")}
        gone = db.execute("SELECT COUNT(*) FROM old.torrents WHERE hash NOT IN "
                          "(SELECT hash FROM main.torrents)").fetchone()[0]
        if gone:
            lost.append(f"{gone} torrent{'s' * (gone != 1)}")
        for name, table, query in GROWS:
            if table not in tables["old"]:
                continue  # a backup from before this was recorded
            now = {} if table not in tables["main"] else {
                r[0]: r[1:] for r in db.execute(query.format("main"))}
            days = [day for day, *had in db.execute(query.format("old"))
                    if any((h or 0) > (n or 0) for h, n in zip(had, now.get(day, [0] * 9)))
                    and any(had)]
            if days and days[0] is not None:
                first, last = (f"{dt.datetime.fromtimestamp(d * 86400 + 43200):%b %d, %Y}"
                               for d in (min(days), max(days)))
                lost.append(f"{name} for {first}" + (f" to {last}" if last != first else ""))
            elif days:
                lost.append(name)
    return lost


def make_backup(db_path, folder, compare=True):
    if not folder.parent.is_dir():
        raise RuntimeError(f"{folder.parent} isn't there. "
                           "If it's in the cloud, is that app running?")
    folder.mkdir(exist_ok=True)
    work, older = (db_path.with_name(f"{db_path.stem}.{x}-{os.getpid()}.tmp")
                   for x in ("backup", "older"))
    partial = folder / f"qbt_history {os.getpid()}.partial"
    before = settings(db_path).get("backup_problem")
    try:
        # SQLite's own backup gives a consistent copy even while we're writing to the original.
        with closing(connect(db_path)) as db, closing(sqlite3.connect(work)) as copy:
            db.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")
        check_database(work)

        # Compare with the last good backup. A problem stays until it's fixed or accepted.
        problem, unreadable = None, []
        known = [folder / before["good"]] if before and before.get("good") else []
        for f in [*known, *backups_in(folder)] if compare else []:
            try:
                unpack_backup(f, older)
            except (OSError, EOFError, RuntimeError, sqlite3.Error, zlib.error):
                unreadable.append(f.name)
                continue
            lost = missing_from(work, older)
            if lost:
                problem = {"good": f.name, "lost": lost,
                           "since": before["since"] if before else int(time.time())}
            break
        if unreadable and not problem:
            problem = {"unreadable": sorted(set(unreadable)), "since": int(time.time())}

        with open(work, "rb") as a, gzip.open(partial, "wb", 6) as b:
            shutil.copyfileobj(a, b, 1 << 20)
        with open(work, "rb") as a, gzip.open(partial, "rb") as b:
            if digest(a) != digest(b):
                raise RuntimeError("the copy in the backup folder doesn't match")
        target = folder / f"qbt_history {dt.date.today()}.db.gz"
        timed = any(f.name.startswith(target.name[:-6] + " ") for f in backups_in(folder))
        # Normally one copy a day. After a problem, never replace a copy that we may need.
        while target.exists() and (problem or before) or timed and " " not in target.name[12:]:
            target = folder / f"qbt_history {dt.datetime.now():%Y-%m-%d %H%M%S}.db.gz"
            if target.exists():
                time.sleep(.2)
        os.replace(partial, target)
    finally:
        for f in (work, older, partial):
            f.unlink(missing_ok=True)
    settings(db_path, backup_problem=problem)
    backup_status["problem"] = problem
    if problem:
        log.warning("Backup problem, so no old backups will be deleted: %s", problem)
    else:
        found = backups_in(folder)
        keep, months = set(found[:KEEP_NEWEST]), {}
        for f in found:
            months.setdefault(BACKUP_NAME.fullmatch(f.name)[1][:7], f)
        keep.update(months.values())
        for f in found:
            if f not in keep:
                f.unlink()
    with closing(connect(db_path)) as db:
        set_meta(db, "last_backup", int(time.time()))
    return target


def clear_leftovers(db_path):
    """Remove working copies left behind by a backup that was killed partway."""
    for f in db_path.parent.glob(f"{db_path.stem}.*.tmp"):
        if time.time() - f.stat().st_mtime > 86400:
            f.unlink(missing_ok=True)


def backup_forever(db_path, stop):
    try:
        clear_leftovers(db_path)
    except OSError as e:
        log.warning("Couldn't clear old temporary files: %s", e)
    while not stop.is_set():
        folder = backup_folder(db_path)
        try:
            with closing(connect(db_path)) as db:
                meta = meta_of(db)
                if folder and "backups_since" not in meta:
                    set_meta(db, "backups_since", int(time.time()))
                    meta = meta_of(db)
            last = meta.get("last_backup")
            backup_status.update(folder=str(folder) if folder else None, last=last,
                                 since=meta.get("backups_since"),
                                 problem=settings(db_path).get("backup_problem"))
            due = last is None or (dt.date.fromtimestamp(last) != dt.date.today()
                                   and time.time() - last > 20 * 3600)
            if folder and due:
                target = make_backup(db_path, folder)
                log.info("Backed up to %s", target)
                backup_status.update(last=int(time.time()), error=None)
        except Exception as e:
            if backup_status["error"] != str(e):
                log.warning("Backup failed, trying again every 10 minutes: %s", e)
            backup_status["error"] = str(e)
        stop.wait(600)


def restore(args, run_file):
    source = Path(args.restore) if args.restore != "newest" else None
    if source is None:
        folder = backup_folder(args.db)
        found = backups_in(folder) if folder and folder.is_dir() else []
        if not found:
            sys.exit("No backups found.")
        good = (settings(args.db).get("backup_problem") or {}).get("good")
        source = next((f for f in found if f.name == good), found[0])
    work = args.db.with_name(args.db.stem + ".restore.tmp")
    try:
        unpack_backup(source, work)
    except (OSError, EOFError, RuntimeError, sqlite3.Error, zlib.error) as e:
        work.unlink(missing_ok=True)
        sys.exit(f"Can't use {source}: {e}. Nothing was changed.")
    stop_running(run_file)
    if args.db.exists():
        try:  # fold any unsaved WAL into the main file, so that one file is the whole database
            with closing(sqlite3.connect(args.db)) as db:
                db.execute("PRAGMA journal_mode=DELETE")
        except sqlite3.DatabaseError:
            pass  # damaged, which may be why we're here; still set it aside
        aside = f"{args.db.stem} before restore {dt.datetime.now():%Y-%m-%d %H%M%S}"
        for end in ("", "-wal", "-shm"):
            old = Path(f"{args.db}{end}")
            if old.exists():
                old.rename(args.db.with_name(f"{aside}{args.db.suffix}{end}"))
        print(f"Your current database was set aside as: {aside}{args.db.suffix}")
    os.replace(work, args.db)
    print(f"Restored {source.name}")
    start_hidden(args, run_file)
