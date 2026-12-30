"""The newest readings, in memory, and the loop that takes them."""
import datetime as dt
import logging
import sqlite3
import threading
import time
import urllib.error
from contextlib import closing

from .backup import backup_status
from .storage import (
    COARSE,
    MAX_GAP,
    SAVE_EVERY,
    SWARM_EVERY,
    TICK,
    connect,
    coverage,
    pack_finished_hours,
    readings,
    record,
    swarm_rows,
    swarm_steps,
)

LIVE_SPAN, LIVE_STEP = 1800, 10  # the live view: 30 minutes in 10-second points
log = logging.getLogger("qbt_history")
status = {"last_ok": None, "error": "Waiting for the first poll"}


class Live:
    """The newest readings, in memory: the live view, plus whatever isn't saved yet."""

    def __init__(self):
        self.lock = threading.Lock()
        self.torrents = []    # the latest reply from qBittorrent
        self.at = None        # when that was
        self.base = {}        # hash -> (up, down, added_on) that the next reading is compared to
        self.base_at = None   # the 2-second mark that belongs to
        self.slots = {}       # start of a watched 2 seconds -> {hash: [up, down]} in bytes
        self.missed = {}      # start -> {hash: up} moved while we weren't watching
        self.flushed = 0      # readings before this are on disk
        self.saved = {}       # hash -> (up, down) at the last save to disk
        self.swarm = {}       # hash -> [(time, seeds, peers, linked seeds, linked peers)]
        self.swarm_at = 0     # when we last looked at those
        self.earlier = {}     # hash -> bytes uploaded before it was deleted and added back
        self.gone_up = 0      # bytes uploaded by torrents that have since been deleted
        self.all_time = None  # (up, down) for everything ever, from qBittorrent
        self.today = {}       # hash -> (up, down) since midnight, as of the last save

    def load(self, db, now):
        """Pick up where the last run stopped."""
        last = db.execute("SELECT MAX(stop) FROM watched").fetchone()[0]
        if last is None or last > now:
            return
        self.flushed = self.base_at = last
        names = {}
        for r in db.execute("SELECT * FROM torrents"):
            names[r["id"]] = r["hash"]
            self.base[r["hash"]] = (r["uploaded"], r["downloaded"], r["added_on"])
        for tid, h in names.items():
            self.swarm[h] = [tuple(x)[1:] for x in swarm_rows(db, tid, now - LIVE_SPAN - 60, now)]
        start = int(now - LIVE_SPAN - 60) // TICK * TICK
        count = max(0, (last - start) // TICK)
        for k, c in enumerate(coverage(db, start, count, TICK)):
            if c:
                self.slots[start + k * TICK] = {}
        for tid, (up, down) in readings(db, start, count, TICK).items():
            for k in range(count):
                if (up[k] or down[k]) and start + k * TICK in self.slots:
                    self.slots[start + k * TICK][names[tid]] = [up[k], down[k]]

    def add(self, torrents, now):
        with self.lock:
            self.torrents, self.at = torrents, now
            mark = int((now + .5) // TICK * TICK)
            last = self.base_at
            if last is not None and mark <= last:
                if last - mark > MAX_GAP:  # the clock was set back
                    self.base_at = None
                return
            before = self.base
            self.base = {t["hash"]: (t["uploaded"], t["downloaded"], t.get("added_on", 0))
                         for t in torrents}
            self.base_at = mark
            keep = min(now - LIVE_SPAN - 60, self.flushed)
            for d in (self.slots, self.missed):
                for old in [b for b in d if b < keep]:
                    del d[old]
            if last is None:
                return
            watched = mark - last <= MAX_GAP
            marks = range(last, mark, TICK)
            if watched:
                for m in marks:
                    self.slots[m] = {}
            for t in torrents:
                old = before.get(t["hash"])
                if not old or old[2] != t.get("added_on", 0):
                    continue
                up, down = max(0, t["uploaded"] - old[0]), max(0, t["downloaded"] - old[1])
                if not (up or down):
                    continue
                if not watched:
                    self.missed.setdefault(mark - TICK, {})[t["hash"]] = up
                    continue
                n = len(marks)  # usually 1; more if a reply was slow
                for i, m in enumerate(marks):
                    self.slots[m][t["hash"]] = [up * (i + 1) // n - up * i // n,
                                                down * (i + 1) // n - down * i // n]

    def flush(self, db):
        """Write the readings that aren't on disk yet, then pack any hour that is complete."""
        with self.lock:
            new = sorted(m for m in self.slots if m >= self.flushed)
            rows = [(m, h, up, down) for m in new for h, (up, down) in self.slots[m].items()]
        if not new:
            return
        ids = dict(db.execute("SELECT hash, id FROM torrents").fetchall())
        runs = []
        for m in new:
            if runs and runs[-1][1] == m:
                runs[-1][1] = m + TICK
            else:
                runs.append([m, m + TICK])
        with db:
            db.executemany("INSERT OR IGNORE INTO readings_recent VALUES (?,?,?,?)",
                           [(m, ids[h], up, down) for m, h, up, down in rows if h in ids])
            for start, stop in runs:
                if not db.execute("UPDATE watched SET stop = ? WHERE stop = ?",
                                  (stop, start)).rowcount:
                    db.execute("INSERT OR REPLACE INTO watched VALUES (?,?)", (start, stop))
        self.flushed = new[-1] + TICK
        pack_finished_hours(db, self.flushed)

    def save_swarm(self, db, now):
        if 0 <= now - self.swarm_at < SWARM_EVERY - 5:
            return
        self.swarm_at = now
        ids = dict(db.execute("SELECT hash, id FROM torrents").fetchall())
        rows = []
        with self.lock:
            for t in self.torrents:
                seen = self.swarm.setdefault(t["hash"], [])
                new = tuple(t.get(k, 0) for k in
                            ("num_complete", "num_incomplete", "num_seeds", "num_leechs"))
                if not seen or seen[-1][1:] != new:
                    seen.append((int(now), *new))
                    rows.append((ids[t["hash"]], int(now), *new))
                while len(seen) > 1 and seen[1][0] < now - LIVE_SPAN - 60:
                    del seen[0]
        with db:
            db.executemany("INSERT OR REPLACE INTO swarm VALUES (?,?,?,?,?,?)", rows)

    def after_save(self, db, now):
        midnight = dt.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0,
                                                          microsecond=0).timestamp()
        today = {r[0]: (r[1], r[2]) for r in db.execute(
            """SELECT hash, SUM(up), SUM(down) FROM traffic_5min
               JOIN torrents ON id = torrent_id WHERE ts >= ? GROUP BY hash""", (midnight,))}
        here = {t["hash"] for t in self.torrents}
        rows = db.execute("SELECT hash, uploaded, earlier_up FROM torrents").fetchall()
        with self.lock:
            self.earlier = {r[0]: r[2] for r in rows if r[2]}
            self.gone_up = sum(r[1] + r[2] for r in rows if r[0] not in here)
            self.today = today
            self.saved = {t["hash"]: (t["uploaded"], t["downloaded"]) for t in self.torrents}

    def summary(self):
        with self.lock:
            sized = [t for t in self.torrents if t.get("size", 0) > 0]
            size = sum(t["size"] for t in sized)
            up_today = sum(v[0] for v in self.today.values())
            down_today = sum(v[1] for v in self.today.values())
            gainer = None
            for t in self.torrents:
                was = self.saved.get(t["hash"], (t["uploaded"], t["downloaded"]))
                up = max(0, t["uploaded"] - was[0])
                up_today += up
                down_today += max(0, t["downloaded"] - was[1])
                if t.get("size", 0) > 0:
                    gain = (self.today.get(t["hash"], (0, 0))[0] + up) / t["size"]
                    if gain > 0 and (not gainer or gain > gainer["gain"]):
                        gainer = {"hash": t["hash"], "name": t["name"], "gain": gain}
            return {
                "status": dict(status), "count": len(self.torrents),
                "allTime": self.all_time, "backup": dict(backup_status),
                "ratio": sum(t["uploaded"] for t in sized) / size if size else None,
                "upToday": up_today, "downToday": down_today, "gainer": gainer,
                "upNow": sum(t.get("upspeed", 0) for t in self.torrents),
                "downNow": sum(t.get("dlspeed", 0) for t in self.torrents),
                "active": sum(1 for t in self.torrents
                              if t.get("upspeed", 0) or t.get("dlspeed", 0))}

    def view(self, now):
        with self.lock:
            end = int(now // LIVE_STEP * LIVE_STEP)
            starts = list(range(end - LIVE_SPAN, end + 1, LIVE_STEP))
            n, series, missed, cover = len(starts), {}, {}, [0] * len(starts)
            for m, moved in self.slots.items():
                i = (m - starts[0]) // LIVE_STEP
                if not 0 <= i < n:
                    continue
                cover[i] += TICK
                for h, (up, down) in moved.items():
                    u, d = series.setdefault(h, ([0] * n, [0] * n))
                    u[i] += up
                    d[i] += down
            for m, moved in self.missed.items():
                i = (m - starts[0]) // LIVE_STEP
                if 0 <= i < n:
                    for h, up in moved.items():
                        missed.setdefault(h, []).append([i, up])
            torrents = []
            for t in self.torrents:
                up, down = series.get(t["hash"], (None, None))
                torrents.append({
                    "hash": t["hash"], "name": t["name"], "category": t.get("category", ""),
                    "size": t.get("size", 0), "added": t.get("added_on", 0), "seen": now,
                    "completed": max(0, t.get("completion_on", 0)) or None,
                    "allUp": t["uploaded"], "earlier": self.earlier.get(t["hash"], 0),
                    "removed": False, "up": up, "down": down,
                    "missed": missed.get(t["hash"], []),
                    "swarm": swarm_steps(self.swarm.get(t["hash"], []), starts)})
            return {"starts": starts, "end": now, "unit": "rate", "step": LIVE_STEP,
                    "goneUp": self.gone_up, "started": starts[0], "cover": cover,
                    "torrents": torrents}


def poll_forever(client, db_path, live, stop):
    failures, save_at = 0, 0
    with closing(connect(db_path)) as db:
        db.execute("PRAGMA synchronous=NORMAL")

        def save(torrents, now):
            record(db, torrents, int(now))
            live.flush(db)
            live.save_swarm(db, now)
            live.after_save(db, now)
            try:
                live.all_time = client.all_time()
                with db:
                    db.execute("INSERT OR REPLACE INTO all_time VALUES (?,?,?)",
                               (int(now) // COARSE * COARSE, *live.all_time))
            except (OSError, KeyError, ValueError):
                pass  # nice to have, never worth stopping for

        while not stop.is_set():
            wait = None
            try:
                now = time.time()
                torrents = client.torrents()
                live.add(torrents, now)
                # Save right after reconnecting too, so the gap is dated properly.
                if now >= save_at or status["error"]:
                    save(torrents, now)
                    save_at = now + SAVE_EVERY
                if status["error"]:
                    log.info("Connected to qBittorrent, reading every %ss", TICK)
                status.update(last_ok=int(now), error=None)
                failures = 0
            except Exception as e:
                failures += 1
                wait = 5
                if isinstance(e, PermissionError):
                    # qBittorrent bans an address after repeated bad logins, so back off.
                    msg, wait = str(e), min(3600, 30 * 2 ** min(failures, 7))
                elif isinstance(e, (urllib.error.URLError, OSError)):
                    msg = (f"Can't reach qBittorrent at {client.url}. Recording picks up by "
                           "itself once it's running with its Web UI on.")
                else:
                    msg = f"{type(e).__name__}: {e}"
                if msg != status["error"]:
                    log.warning("%s (%s)", msg, e)
                status["error"] = msg
                if failures == 1 and live.at:
                    try:
                        save(live.torrents, live.at)  # don't leave the last minute unsaved
                    except sqlite3.Error as e2:
                        log.warning("Couldn't save: %s", e2)
            # Stay on even 2-second marks, so each reading covers exactly one slot.
            stop.wait(wait or TICK - time.time() % TICK)
        if live.at:
            save(live.torrents, live.at)
