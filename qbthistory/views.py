"""Turns what is stored into what the charts draw."""
import bisect
import datetime as dt

from .storage import COARSE, FINE, TICK, coverage, meta_of, readings, swarm_rows, swarm_steps

# How far back each button goes (in hours), and the detail that Auto picks for it. With Auto, Live
# comes from memory in 10-second points instead, so its entry is only for the coarser details.
RANGES = {"live": (.5, "5min"), "6h": (6, "5min"), "24h": (24, "30min"), "7d": (7 * 24, "3h"),
          "30d": (30 * 24, "day"), "90d": (90 * 24, "day"), "1y": (365 * 24, "week"),
          "all": (None, None)}
# The details to choose from, in seconds. Up to a minute, charts are drawn from the 2-second
# readings as speeds. Above that, they are drawn from the totals, as an amount per bar.
DETAILS = {"2s": 2, "10s": 10, "1min": 60, "5min": 300, "1h": 3600, "day": 86400,
           "week": 7 * 86400}
MAX_POINTS = 2100  # about what fits across a wide screen; 7 days of 5-minute bars just fits
MAX_AUTO = 450


def bucket_starts(since, end, unit):
    """Bucket boundaries aligned to local clock time, so days stay days across DST."""
    t = dt.datetime.fromtimestamp(since)
    if unit in ("5min", "30min"):
        step = 300 if unit == "5min" else 1800
        return list(range(int(since) // step * step, end, step))
    t = t.replace(minute=0, second=0, microsecond=0)
    if unit == "1h":
        step = dt.timedelta(hours=1)
    elif unit == "3h":
        t, step = t.replace(hour=t.hour // 3 * 3), dt.timedelta(hours=3)
    else:
        t, step = t.replace(hour=0), dt.timedelta(days=1)
        if unit == "week":
            t, step = t - dt.timedelta(days=t.weekday()), dt.timedelta(days=7)
        elif unit == "month":
            t, step = t.replace(day=1), None
    out = []
    while t.timestamp() < end:
        out.append(int(t.timestamp()))
        t = t + step if step else (t + dt.timedelta(days=32)).replace(day=1)
    return out


def details(since, end, first):
    """Why each detail can't be used for a window: {detail: reason}. `first`: oldest reading."""
    out = {}
    for name, step in DETAILS.items():
        if (end - since) / step > MAX_POINTS:
            out[name] = "many"
        elif step > end - since:
            out[name] = "short"
        elif step <= 60 and (first is None or since < first - 60):
            out[name] = "none"
    return out


def view(db, now, last=None, window=None, detail="auto"):
    """What the charts draw: the `last` 6h, 24h and so on, or a fixed (from, to) window."""
    started = meta_of(db).get("started", now)
    first = db.execute("SELECT MIN(start) FROM watched").fetchone()[0]
    if last:
        hours, unit = RANGES[last]
        since, end = int(now - hours * 3600) if hours else started, now
        if not hours:
            days = (now - started) / 86400
            unit = ("30min" if days < 2 else "3h" if days < 10 else "day" if days < 120
                    else "week" if days < 730 else "month")
    else:
        since, end = window
        end = min(end, now)
        since = min(since, end - 20)
        unit = auto_detail(since, end, first)
        if unit == "5min" and end - since < 1800:  # only 5-minute totals exist that far back
            spare = (1800 - (end - since)) // 2
            since, end = since - spare, min(now, end + spare)
    cannot = details(since, end, first)
    if detail not in DETAILS or detail in cannot:
        detail = "auto"
    use = unit if detail == "auto" else detail
    step = {**DETAILS, "30s": 30}.get(use, 3600)
    data = (rates_view(db, since, end, step) if step <= 60
            else totals_view(db, since, end + 1 if last else end, use, now))
    return {**data, "detail": detail, "cannot": cannot, "from": since, "to": end,
            "began": started, "readingsFrom": first}


def auto_detail(since, end, first):
    """The finest detail that still reads well on a chart."""
    span = end - since
    if first is not None and since >= first - 60:
        for name, step in (("2s", 2), ("10s", 10), ("30s", 30), ("1min", 60)):
            if span / step <= MAX_AUTO:
                return name
    return "5min" if span <= MAX_AUTO * 300 else "1h" if span <= MAX_AUTO * 3600 else "day"


def describe(db, series, last_poll, starts, end, extra=lambda r: {}):
    out = []
    for r in db.execute("SELECT * FROM torrents"):
        up, down = series.get(r["id"], (None, None))
        out.append({
            "hash": r["hash"], "name": r["name"], "category": r["category"],
            "size": r["size"], "added": r["added_on"], "seen": r["last_seen"],
            "completed": r["completed_on"], "allUp": r["uploaded"],
            "earlier": r["earlier_up"], "removed": r["last_seen"] < last_poll,
            "swarm": swarm_steps([tuple(x)[1:] for x in swarm_rows(db, r["id"], starts[0], end)],
                                 starts),
            "up": up, "down": down, **extra(r)})
    return out


def uploaded_since(db, ts):
    """{torrent id: bytes uploaded from ts until the last save}"""
    fine, coarse = -(-ts // FINE) * FINE, -(-ts // COARSE) * COARSE
    out = {tid: sum(up) for tid, (up, _) in
           readings(db, ts, (fine - ts) // TICK, TICK).items()} if fine > ts else {}
    for q, a in (("traffic_5min WHERE ts >= ? AND ts < ?", (fine, coarse)),
                 ("traffic_hourly WHERE ts >= ?", (coarse,))):
        for tid, up in db.execute(f"SELECT torrent_id, SUM(up) FROM {q} GROUP BY 1", a):
            out[tid] = out.get(tid, 0) + up
    return out


def totals_view(db, since, end, unit, now):
    """A view made from the 5-minute or hourly totals."""
    meta = meta_of(db)
    starts = bucket_starts(since, end, unit)
    table = "traffic_5min" if unit in ("5min", "30min") else "traffic_hourly"
    n, series = len(starts), {}
    if end <= now:  # finish the last bar
        end = bucket_starts(starts[-1], starts[-1] + 40 * 86400, unit)[1]
    for ts, tid, up, down in db.execute(
            f"SELECT ts, torrent_id, up, down FROM {table} WHERE ts >= ? AND ts < ?",
            (starts[0], end)):
        s = series.setdefault(tid, ([0] * n, [0] * n))
        i = bisect.bisect_right(starts, ts) - 1
        s[0][i] += up
        s[1][i] += down
    after = uploaded_since(db, end) if end < now else {}
    return {"starts": starts, "end": min(end, now), "unit": unit, "partial": end >= now,
            "started": meta.get("started", now),
            "torrents": describe(db, series, meta.get("last_poll", 0), starts, end,
                                 lambda r: {"endUp": r["uploaded"] - after.get(r["id"], 0)})}


def rates_view(db, since, end, step):
    """A view made from the 2-second readings, in points of `step` seconds."""
    since, end = since // step * step, -(-end // step) * step
    count = (end - since) // step
    series, cover = readings(db, since, count, step), coverage(db, since, count, step)
    after, whole = uploaded_since(db, end), {}
    gap = next((i for i in reversed(range(count)) if cover[i] == 0), None)
    if gap is not None:
        whole = uploaded_since(db, since)

    def extra(r):
        tid, out = r["id"], {"endUp": r["uploaded"] - after.get(r["id"], 0)}
        lost = whole.get(tid, 0) - after.get(tid, 0) - sum(series.get(tid, ([],))[0])
        if gap is not None and lost > 0:
            out["missed"] = [[gap, lost]]
        return out

    meta = meta_of(db)
    starts = list(range(since, end, step))
    return {"starts": starts, "end": end, "unit": "rate", "step": step,
            "started": since, "cover": cover,
            "torrents": describe(db, series, meta.get("last_poll", 0), starts, end, extra)}
