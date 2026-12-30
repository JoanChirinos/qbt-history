"""Every 2-second reading should come back exactly, however it was stored."""
import random

from fake import torrent

from qbthistory import live, storage, views


def test_packing_is_exact():
    values = [5, 0, 2 ** 31] + [7] * 1797
    assert list(storage.unpack(storage.pack(values))) == values
    assert storage.pack([0] * 1800) is None


class Run:
    """Takes readings on a fake clock, saving once a minute."""

    def __init__(self, db, start):
        self.db, self.at, self.start, self.up, self.saved = db, start + .01, start, 0, 0
        self.live = live.Live()
        self.poll(save=True)

    def poll(self, step=2, moved=0, save=False):
        self.at += step
        self.up += moved
        now = [torrent("a", self.up, self.up // 7, int(self.at - self.start)),
               torrent("idle", 10 ** 9)]
        self.live.add(now, self.at)
        if save or self.at >= self.saved + 60:
            storage.record(self.db, now, int(self.at))
            self.live.flush(self.db)
            self.live.after_save(self.db, self.at)
            self.saved = self.at

    def restart(self):
        self.poll(save=True)
        self.live = live.Live()
        self.live.load(self.db, self.at)


def test_three_hours_with_a_restart_and_a_gap(db, now):
    random.seed(9)
    run, truth, lost = Run(db, now + 1000), {}, 0
    for i in range(5400):
        moved = random.choice([0, 0, 1000, 5_000_000])
        if i == 2000:
            run.poll(600, moved)  # not watching for 10 minutes
            lost = moved
            continue
        if i == 2500:
            run.restart()
        truth[int(run.at + .5) // 2 * 2] = moved
        run.poll(2, moved)
    run.poll(save=True)
    end = int(run.at)
    assert db.execute("SELECT COUNT(*) FROM readings_packed").fetchone()[0] >= 2
    assert db.execute("SELECT COUNT(*) FROM readings_recent").fetchone()[0] <= 1800
    assert db.execute("SELECT COUNT(*) FROM watched").fetchone()[0] == 2

    first = min(truth)
    tid = db.execute("SELECT id FROM torrents WHERE hash = 'a'").fetchone()[0]
    up = storage.readings(db, first, (end - first) // 2, 2)[tid][0]
    assert all(up[(m - first) // 2] == v for m, v in truth.items())
    assert sum(up) + lost == run.up

    for span, step in ((600, 2), (3000, 10), (7200, 30)):
        zoomed = views.view(db, end, window=(end - span, end))
        assert (zoomed["unit"], zoomed["step"]) == ("rate", step)
        a = next(t for t in zoomed["torrents"] if t["hash"] == "a")
        assert a["endUp"] == run.up
    before = views.view(db, end, window=(now - 9000, now - 8000), detail="2s")
    assert (before["unit"], before["detail"]) == ("5min", "auto")  # before readings began
    assert before["cannot"]["2s"] == "none"

    # Whatever the detail, the same window adds up to the same amount.
    window = (first // 3600 * 3600 + 3600, first // 3600 * 3600 + 7200)
    want = sum(v for m, v in truth.items() if window[0] <= m < window[1])
    for detail in ("10s", "1min", "5min", "1h"):
        got = views.view(db, end, window=window, detail=detail)
        assert got["detail"] == detail
        a = next(t for t in got["torrents"] if t["hash"] == "a")
        # Totals are saved once a minute, so a little can land on the other side of an edge.
        exact = detail in ("10s", "1min")
        assert sum(a["up"]) == want if exact else abs(sum(a["up"]) - want) < 60 * 5_000_000

    view = run.live.view(run.at)
    shown = sum(v for m, v in truth.items() if m >= view["starts"][0])
    assert sum(view["torrents"][0]["up"]) == shown
    for step in (2, 60):
        view = run.live.view(run.at, step)
        shown = sum(v for m, v in truth.items() if m >= view["starts"][0])
        assert sum(view["torrents"][0]["up"]) == shown


def test_details_that_make_sense():
    day = 86400
    assert views.details(0, 1800, 0) == {"1h": "short", "day": "short", "week": "short"}
    assert views.details(0, 7 * day, 0) == {"2s": "many", "10s": "many", "1min": "many"}
    assert views.details(0, 3600, 1000)["10s"] == "none"
    assert set(views.details(0, 365 * day, None)) == {"2s", "10s", "1min", "5min", "1h"}


def test_live_shows_a_gap_as_a_gap(db, now):
    run = Run(db, now)
    for _ in range(100):
        run.poll(2, 1000)
    run.poll(400, 5_000_000)
    run.poll(2, 1000)
    a = run.live.view(run.at)["torrents"][0]
    assert max(a["up"]) < 10_000 and a["missed"][0][1] == 5_000_000
    assert 0 in run.live.view(run.at)["cover"][-30:]


def test_swarm_is_stored_only_when_it_changes(db, now):
    run = live.Live()
    for i in range(40):
        t = torrent("a", num_complete=10 + i // 10, num_incomplete=3, num_seeds=0, num_leechs=1)
        run.add([t], now + i * 60)
        storage.record(db, [t], now + i * 60)
        run.save_swarm(db, now + i * 60)
    assert [r["seeds"] for r in db.execute("SELECT * FROM swarm")] == [10, 11, 12, 13]
    steps = views.view(db, now + 2400, "6h")["torrents"][0]["swarm"]
    assert [s[1:] for s in steps] == [[10, 3], [11, 3], [12, 3], [13, 3]]
