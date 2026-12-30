#!/usr/bin/env python3
"""Shows the page with made-up torrents, so you can look around without qBittorrent.

Nothing here touches your real data. Ctrl+C to stop.
"""
import math
import random
import tempfile
import threading
import time
from pathlib import Path

from qbthistory import live as live_module
from qbthistory import server, storage

GiB = 1024 ** 3
# name, size in GiB, how popular, days since it was added, category, days without an upload
TORRENTS = [
    ("debian-13.2.0-amd64-DVD-1.iso", 3.7, 1.0, 60, "Linux"),
    ("ubuntu-26.04-desktop-amd64.iso", 6.1, .9, 60, "Linux"),
    ("archlinux-2026.12.01-x86_64.iso", 1.3, .5, 28, "Linux"),
    ("Fedora-Workstation-Live-43.iso", 2.4, .35, 60, "Linux"),
    ("linuxmint-22.3-cinnamon-64bit.iso", 2.9, .3, 60, "Linux"),
    ("raspios-bookworm-arm64-full.img.xz", 2.8, .2, 60, "Linux", 9),
    ("LibreOffice_26.8_Win_x86-64.msi", .4, .25, 60, "Software"),
    ("Big Buck Bunny 4K 60fps", .6, .1, 60, "Films", 3),
    ("Sintel (2010) 2160p", 5.1, .15, 60, "Films", 41),
    ("Tears of Steel 4K", 6.3, .12, 60, "Films", 35),
    ("wikipedia_en_all_maxi_2026-10.zim", 111, .8, 60, "Reference"),
    ("Internet Archive 78rpm sampler pack", .3, .12, 12, "Music"),
    ("openSUSE-Tumbleweed-DVD-x86_64.iso", 1.6, .45, 21 / 1440, "Linux"),
]


def busy(ts, phase):
    """More people download in the evening."""
    return max(.05, 1 + .7 * math.sin(ts / 86400 * math.tau + phase * .3))


def build(db_path, now=None, seed=4):
    """Fill a database with 45 days of history and a Live view with 30 minutes."""
    rng, now = random.Random(seed), int(now or time.time())
    start = now - 45 * 86400
    db = storage.connect(db_path)
    storage.set_up(db)
    state = []
    for i, (name, size, popular, age, category, *quiet) in enumerate(TORRENTS):
        added, size = now - int(age * 86400), int(size * GiB)
        old = added < start
        state.append({
            "hash": f"{i:040x}", "name": name, "category": category, "size": size,
            "added_on": added, "completion_on": added + 3600 * (2 + i) if age > 1 else -1,
            "quiet_from": now - quiet[0] * 86400 if quiet else None, "mood": 0, "ratio": 0,
            "uploaded": int(popular * 25 * GiB) if old else 0, "downloaded": size if old else 0,
            "time_active": 0, "seeding_time": (now - added) // 2, "upspeed": 0, "dlspeed": 0,
            "num_complete": int(400 * popular) + 3, "num_incomplete": int(60 * popular) + 1,
            "num_seeds": 0, "num_leechs": 2})
    live = live_module.Live()

    def move(ts, seconds):
        for i, t in enumerate(state):
            if ts < t["added_on"]:
                continue
            t["dlspeed"] = 0
            if t["downloaded"] < t["size"]:
                t["dlspeed"] = int(rng.uniform(1.6, 2.1) * 1024 ** 2)
                t["downloaded"] = min(t["size"], t["downloaded"] + t["dlspeed"] * seconds)
                if t["downloaded"] == t["size"] and t["completion_on"] < 0:
                    t["completion_on"] = ts
            # Speeds drift, rather than jumping about.
            keep = .5 if seconds > 60 else .985
            t["mood"] = keep * t["mood"] + rng.gauss(0, math.sqrt(1 - keep ** 2))
            speed = TORRENTS[i][2] * 90_000 * busy(ts, i) * math.exp(t["mood"] - .5)
            if t["quiet_from"] and ts > t["quiet_from"]:
                speed = 0
            t["uploaded"] += int(speed * seconds)
            t["upspeed"], t["time_active"] = int(speed), t["time_active"] + seconds

    def present(ts):
        return [dict(t) for t in state if t["added_on"] <= ts]

    for ts in range(start, now - 7200, 1800):
        move(ts, 1800)
        storage.record(db, present(ts), ts)
    for n, ts in enumerate(range((now - 7200) // 2 * 2, now, 2)):
        move(ts, 2)
        live.add(present(ts), ts + .01)
        if n % 30 == 0:
            for t in state:
                t["num_incomplete"] = max(0, t["num_incomplete"] + rng.randint(-1, 1))
            storage.record(db, present(ts), ts)
            live.flush(db)
            live.save_swarm(db, ts)
            live.after_save(db, ts)
    live.all_time = (sum(t["uploaded"] for t in state) * 3, sum(t["size"] for t in state) * 2)
    with db:
        db.execute("INSERT OR IGNORE INTO watched VALUES (?,?)", (start, now - 7300))
    db.close()
    live_module.status.update(last_ok=now, error=None)

    def keep_going():
        while True:
            time.sleep(2 - time.time() % 2)
            ts = time.time()
            move(ts, 2)
            live.add(present(ts), ts)

    return live, keep_going


def main(port=8788):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "demo.db"
        print("Making up some torrents...")
        live, keep_going = build(path)
        threading.Thread(target=keep_going, daemon=True).start()
        web = server.Server(("127.0.0.1", port), server.make_handler(path, port, live))
        print(f"Demo: http://127.0.0.1:{port}  (Ctrl+C to stop)")
        try:
            web.serve_forever()
        except KeyboardInterrupt:
            web.server_close()


if __name__ == "__main__":
    main()
