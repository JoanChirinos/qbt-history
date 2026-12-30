from fake import torrent

from qbthistory import views
from qbthistory.insights import insights
from qbthistory.storage import record


def test_milestones_and_dry_spells(db, now):
    done = {"completion_on": 50}
    record(db, [torrent("m", 500, **done), torrent("old", 6000, **done)], now)
    for i in range(1, 49):
        record(db, [torrent("m", 500 + i * 20, active=i * 3600, seeding_time=i * 3600, **done),
                    torrent("old", 6000, **done)], now + i * 3600)
    db.execute("INSERT INTO watched VALUES (?,?)", (now, now + 48 * 3600))
    got = insights(db, now + 48 * 3600)
    m, old = got["torrents"]
    assert abs(m["passed"][1] - (now + 25 * 3600)) <= 3600 and m["next"] == 5
    assert abs(m["eta"] - (5000 - 1460) / (960 / 172800)) < 20000
    assert old["passed"] == {1: 0, 5: 0} and old["eta"] is None  # 0: before we started
    assert not old["everSeen"] and old["quietSince"] == now
    assert abs(sum(v * 3600 for row in got["times"] for v in row if v) - 960) < 30


def test_every_range_works_on_an_empty_and_a_full_database(db, now):
    record(db, [torrent("a", 1)], now)
    record(db, [torrent("a", 500, active=3600)], now + 3600)
    for name in set(views.RANGES) - {"live"}:  # an hour does not fit in it
        got = views.view(db, now + 3700, name)
        assert len(got["starts"]) == len(got["torrents"][0]["up"])
        assert sum(got["torrents"][0]["up"]) == 499
