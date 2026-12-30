"""The database: tables, saving readings, and packing them away.

What is stored, all of it kept forever:
    readings_recent   every 2-second reading of the current hour, one row each
    readings_packed   the same for finished hours, one compressed block per torrent
    watched           when readings were being taken, to tell "idle" from "not running"
    swarm             seeders and downloaders per torrent, stored when they change
    traffic_5min and traffic_hourly   totals, so that long ranges load fast
    all_time          qBittorrent's own all-time totals, hourly
"""
import array
import bisect
import sqlite3
import sys
import zlib

FINE, COARSE = 300, 3600  # seconds per stored row: 5-minute detail, hourly rollup
TICK = 2                  # seconds between readings
SAVE_EVERY = 60           # seconds between writes to disk
SWARM_EVERY = 60          # seconds between looks at how many seeders and downloaders there are
MAX_GAP = 15              # readings further apart than this count as a gap
SCHEMA = """
CREATE TABLE IF NOT EXISTS torrents (
  id INTEGER PRIMARY KEY, hash TEXT UNIQUE NOT NULL, name TEXT, category TEXT,
  size INTEGER, added_on INTEGER, uploaded INTEGER, downloaded INTEGER,
  time_active INTEGER, ratio REAL, last_seen INTEGER);
-- up/down are bytes moved during the period that starts at ts (unix seconds)
CREATE TABLE IF NOT EXISTS traffic_5min (
  ts INTEGER, torrent_id INTEGER, up INTEGER, down INTEGER,
  PRIMARY KEY (ts, torrent_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS traffic_hourly (
  ts INTEGER, torrent_id INTEGER, up INTEGER, down INTEGER,
  PRIMARY KEY (ts, torrent_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS readings_recent (
  ts INTEGER, torrent_id INTEGER, up INTEGER, down INTEGER,
  PRIMARY KEY (ts, torrent_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS readings_packed (
  hour INTEGER, torrent_id INTEGER, up BLOB, down BLOB, PRIMARY KEY (hour, torrent_id));
CREATE TABLE IF NOT EXISTS watched (start INTEGER PRIMARY KEY, stop INTEGER);
-- seeds and peers are the whole swarm; the linked_ ones are connected to us. Written on change.
CREATE TABLE IF NOT EXISTS swarm (
  torrent_id INTEGER, ts INTEGER, seeds INTEGER, peers INTEGER,
  linked_seeds INTEGER, linked_peers INTEGER, PRIMARY KEY (torrent_id, ts)) WITHOUT ROWID;
-- qBittorrent's own totals, which include torrents deleted before we started; hourly
CREATE TABLE IF NOT EXISTS all_time (ts INTEGER PRIMARY KEY, up INTEGER, down INTEGER);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value INTEGER);
"""
NEW_COLUMNS = {  # added after version 1
    "completed_on": "INTEGER", "seeding_time": "INTEGER",
    # Uploaded before the torrent was deleted and added again, which resets its counter.
    "earlier_up": "INTEGER NOT NULL DEFAULT 0"}


def set_up(db):
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    have = {r["name"] for r in db.execute("PRAGMA table_info(torrents)")}
    for name, kind in NEW_COLUMNS.items():
        if name not in have:
            db.execute(f"ALTER TABLE torrents ADD COLUMN {name} {kind}")


def connect(path):
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    return db


def meta_of(db):
    return dict(db.execute("SELECT key, value FROM meta").fetchall())


def set_meta(db, key, value):
    with db:
        db.execute("INSERT INTO meta VALUES (?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def spread(total, start, end):
    """Split bytes evenly over the 5-minute periods between start and end."""
    first, last = start // FINE * FINE, end // FINE * FINE
    if first == last:
        return [(last, total)]
    out, given = [], 0
    for ts in range(first, last + FINE, FINE):
        upto = total * (min(ts + FINE, end) - start) // (end - start)
        out.append((ts, upto - given))
        given = upto
    return out


def record(db, torrents, now):
    """Store what changed since the previous poll."""
    row = db.execute("SELECT value FROM meta WHERE key='last_poll'").fetchone()
    last_poll = row[0] if row else None
    known = {r["hash"]: r for r in db.execute("SELECT * FROM torrents")}
    with db:
        for t in torrents:
            up, down = t["uploaded"], t["downloaded"]
            active, added = t.get("time_active", 0), t.get("added_on", 0)
            old = known.get(t["hash"])
            if old and old["added_on"] == added:
                # A counter can step back slightly if qBittorrent crashed: ignore that.
                d_up = max(0, up - old["uploaded"])
                d_down = max(0, down - old["downloaded"])
                d_active = active - old["time_active"]
            elif old:  # deleted and added back: keep the old total, count the new one from 0
                db.execute("UPDATE torrents SET earlier_up = earlier_up + uploaded WHERE hash = ?",
                           (t["hash"],))
                d_up, d_down, d_active = up, down, active
            elif last_poll and added >= last_poll - 120:
                d_up, d_down, d_active = up, down, active  # new, so all of it is ours
            else:
                d_up = d_down = d_active = 0  # existed before tracking: baseline only
            db.execute(
                """INSERT INTO torrents (hash, name, category, size, added_on, uploaded,
                       downloaded, time_active, ratio, last_seen, completed_on, seeding_time)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(hash) DO UPDATE SET name=excluded.name,
                       category=excluded.category, size=excluded.size,
                       added_on=excluded.added_on, uploaded=excluded.uploaded,
                       downloaded=excluded.downloaded, time_active=excluded.time_active,
                       ratio=excluded.ratio, last_seen=excluded.last_seen,
                       completed_on=excluded.completed_on,
                       seeding_time=excluded.seeding_time""",
                (t["hash"], t["name"], t.get("category", ""), t.get("size", 0), added,
                 up, down, active, t.get("ratio", 0), now,
                 max(0, t.get("completion_on", 0)) or None, t.get("seeding_time")))
            if not (d_up or d_down):
                continue
            tid = db.execute("SELECT id FROM torrents WHERE hash=?", (t["hash"],)).fetchone()[0]
            # After a gap (this script was off, or the PC slept), use the time the torrent
            # was really active to decide how far back to spread the traffic.
            gap = max(0, now - (last_poll or now))
            start = now - min(gap, max(d_active, 0))
            for (ts, u), (_, d) in zip(spread(d_up, start, now), spread(d_down, start, now)):
                for table, size in (("traffic_5min", FINE), ("traffic_hourly", COARSE)):
                    db.execute(
                        f"""INSERT INTO {table} VALUES (?,?,?,?)
                            ON CONFLICT(ts, torrent_id) DO UPDATE SET
                            up=up+excluded.up, down=down+excluded.down""",
                        (ts // size * size, tid, u, d))
        db.execute("INSERT INTO meta VALUES ('last_poll', ?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (now,))
        db.execute("INSERT OR IGNORE INTO meta VALUES ('started', ?)", (now,))


def pack(values):
    """Compress one hour of readings. Grouping the bytes by place makes them shrink better."""
    if not any(values):
        return None
    a = array.array("I", values)
    if sys.byteorder == "big":
        a.byteswap()
    b = a.tobytes()
    return zlib.compress(b"".join(b[i::4] for i in range(4)), 6)


def unpack(blob):
    b, n = zlib.decompress(blob), COARSE // TICK
    out = bytearray(4 * n)
    for i in range(4):
        out[i::4] = b[i * n:(i + 1) * n]
    a = array.array("I", bytes(out))
    if sys.byteorder == "big":
        a.byteswap()
    return a


def pack_finished_hours(db, through):
    first = db.execute("SELECT MIN(ts) FROM readings_recent").fetchone()[0]
    if first is None:
        return
    for hour in range(first // COARSE * COARSE, through - COARSE + 1, COARSE):
        found = {}
        for ts, tid, up, down in db.execute(
                "SELECT * FROM readings_recent WHERE ts >= ? AND ts < ?", (hour, hour + COARSE)):
            u, d = found.setdefault(tid, ([0] * (COARSE // TICK), [0] * (COARSE // TICK)))
            u[(ts - hour) // TICK], d[(ts - hour) // TICK] = up, down
        with db:
            db.executemany("INSERT OR IGNORE INTO readings_packed VALUES (?,?,?,?)",
                           [(hour, tid, pack(u), pack(d)) for tid, (u, d) in found.items()])
            db.execute("DELETE FROM readings_recent WHERE ts >= ? AND ts < ?",
                       (hour, hour + COARSE))


def readings(db, start, count, step):
    """{torrent id: (up, down)} with `count` sums of `step` seconds each, from `start`."""
    end, per, out = start + count * step, step // TICK, {}

    def lists(tid):
        return out.setdefault(tid, ([0] * count, [0] * count))

    for hour, tid, *blobs in db.execute(
            "SELECT * FROM readings_packed WHERE hour > ? AND hour < ?", (start - COARSE, end)):
        for into, blob in zip(lists(tid), blobs):
            if blob:
                a = unpack(blob)
                for i in range(0, len(a), per):
                    k = (hour + i * TICK - start) // step
                    if 0 <= k < count:
                        into[k] += sum(a[i:i + per])
    for ts, tid, up, down in db.execute(
            "SELECT * FROM readings_recent WHERE ts >= ? AND ts < ?", (start, end)):
        u, d = lists(tid)
        u[(ts - start) // step] += up
        d[(ts - start) // step] += down
    return out


def coverage(db, start, count, step):
    """Seconds of each step during which readings were being taken."""
    out, end = [0] * count, start + count * step
    for a, b in db.execute("SELECT start, stop FROM watched WHERE stop > ? AND start < ?",
                           (start, end)):
        a, b = max(a, start), min(b, end)
        for k in range((a - start) // step, (b - 1 - start) // step + 1):
            out[k] += min(b, start + (k + 1) * step) - max(a, start + k * step)
    return out


def swarm_rows(db, tid, since, end):
    """The swarm sizes during a window, and the last one before it."""
    first = db.execute("SELECT MAX(ts) FROM swarm WHERE torrent_id = ? AND ts <= ?",
                       (tid, since)).fetchone()[0]
    return db.execute("SELECT * FROM swarm WHERE torrent_id = ? AND ts >= ? AND ts < ? "
                      "ORDER BY ts", (tid, first or since, end)).fetchall()


def swarm_steps(rows, starts):
    """[[index, seeds, peers]] for each point on the chart where the numbers change."""
    out = []
    for ts, seeds, peers, *_ in rows:
        i = max(0, bisect.bisect_right(starts, ts) - 1)
        if out and out[-1][0] == i:
            out[-1][1:] = [seeds, peers]
        elif not out or out[-1][1:] != [seeds, peers]:
            out.append([i, seeds, peers])
    return out
