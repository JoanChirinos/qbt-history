"""The Insights page: leaderboards, upload times, dead weight and milestones."""
import datetime as dt

from .storage import COARSE, FINE, meta_of

MILESTONES = (1, 5, 10)  # ratios worth a date on the Insights page


def upload_times(db):
    """Average upload speed by weekday (Monday first) and hour, while we were recording."""
    moved, secs = [[0] * 24 for _ in range(7)], [[0] * 24 for _ in range(7)]
    first = db.execute("SELECT MIN(start) FROM watched").fetchone()[0]
    if first is None:
        return None
    for ts, up in db.execute("SELECT ts, SUM(up) FROM traffic_hourly WHERE ts >= ? GROUP BY ts",
                             (first // COARSE * COARSE,)):
        t = dt.datetime.fromtimestamp(ts)
        moved[t.weekday()][t.hour] += up
    for a, b in db.execute("SELECT start, stop FROM watched"):
        while a < b:
            end = min(b, a // COARSE * COARSE + COARSE)
            t = dt.datetime.fromtimestamp(a)
            secs[t.weekday()][t.hour] += end - a
            a = end
    return [[moved[d][h] / secs[d][h] if secs[d][h] >= 600 else None for h in range(24)]
            for d in range(7)]


def insights(db, now):
    meta = meta_of(db)
    started, last_poll = meta.get("started", now), meta.get("last_poll", 0)
    month = dt.datetime.fromtimestamp(now).replace(day=1, hour=0, minute=0, second=0,
                                                   microsecond=0).timestamp()
    this_month = dict(db.execute("SELECT torrent_id, SUM(up) FROM traffic_hourly "
                                 "WHERE ts >= ? GROUP BY 1", (month,)).fetchall())
    window = max(started, now - 14 * 86400)  # what the forecasts are based on
    recent = dict(db.execute("SELECT torrent_id, SUM(up) FROM traffic_5min "
                             "WHERE ts >= ? GROUP BY 1", (window // FINE * FINE,)).fetchall())
    last_up = dict(db.execute("SELECT torrent_id, MAX(ts) FROM traffic_5min "
                              "WHERE up > 0 GROUP BY 1").fetchall())
    hourly = {}
    for tid, ts, up in db.execute("SELECT torrent_id, ts, up FROM traffic_hourly "
                                  "WHERE up > 0 ORDER BY ts"):
        hourly.setdefault(tid, []).append((ts, up))
    out = []
    for r in db.execute("SELECT * FROM torrents"):
        tid, size, up = r["id"], r["size"] or 0, r["uploaded"]
        rows = [x for x in hourly.get(tid, []) if x[0] >= r["added_on"] // COARSE * COARSE]
        passed, total = {}, up - sum(x[1] for x in rows)
        if size > 0:
            passed = {m: 0 for m in MILESTONES if total >= m * size}  # 0: before we started
            for ts, more in rows:
                for m in MILESTONES:
                    if m not in passed and total + more >= m * size:
                        sofar, passed[m] = total, ts
                        for fine, u in db.execute(
                                "SELECT ts, up FROM traffic_5min WHERE torrent_id = ? AND ts >= ? "
                                "AND ts < ? ORDER BY ts", (tid, ts, ts + COARSE)):
                            sofar += u
                            if sofar >= m * size:
                                passed[m] = fine
                                break
                total += more
        ahead = next((m for m in MILESTONES if m not in passed), None)
        speed, eta = recent.get(tid, 0) / max(1, now - window), None
        if size > 0 and ahead and speed and now - window >= 86400:
            eta = (ahead * size - up) / speed
        # Quiet since the last upload, or since we started looking if there hasn't been one.
        since = max(last_up.get(tid, 0), started, r["completed_on"] or r["added_on"] or 0)
        out.append({
            "hash": r["hash"], "name": r["name"], "category": r["category"], "size": size,
            "ratio": up / size if size > 0 else None, "removed": r["last_seen"] < last_poll,
            "done": bool(r["completed_on"]), "seeding": r["seeding_time"],
            "month": this_month.get(tid, 0), "quietSince": since,
            "everSeen": tid in last_up, "passed": passed, "next": ahead, "eta": eta})
    return {"now": now, "started": started, "month": month, "torrents": out,
            "times": upload_times(db), "canForecast": now - window >= 86400}
