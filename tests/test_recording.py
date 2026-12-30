import pytest
from fake import FakeQbt, torrent

from qbthistory.client import QBittorrent
from qbthistory.storage import connect, record, set_up, spread
from qbthistory.views import history


def totals(db, table="traffic_5min"):
    return tuple(db.execute(f"SELECT IFNULL(SUM(up), 0), IFNULL(SUM(down), 0) FROM {table}")
                 .fetchone())


def test_spread_loses_nothing():
    for total, start, end in ((1000, 7, 7), (1001, 0, 899), (3, 100, 5000)):
        assert sum(v for _, v in spread(total, start, end)) == total


def test_first_reading_is_only_a_baseline(db, now):
    record(db, [torrent("a", 500, 900, 1000)], now)
    assert totals(db) == (0, 0)


def test_growth_and_new_torrents_count(db, now):
    record(db, [torrent("a", 500, 900, 1000)], now)
    record(db, [torrent("a", 600, 900, 1060), torrent("b", 7, 50, 30, added=now + 20)], now + 60)
    assert totals(db) == (107, 50) == totals(db, "traffic_hourly")


def test_after_sleep_traffic_lands_where_the_torrent_was_active(db, now):
    record(db, [torrent("a", 0, 0, 0)], now)
    record(db, [torrent("a", 1000, 0, 30)], now + 28800)  # 8 hours later, 30 seconds active
    assert db.execute("SELECT MIN(ts) FROM traffic_5min").fetchone()[0] >= now + 28800 - 600
    record(db, [torrent("a", 99000, 0, 30 + 28800)], now + 57600)  # active the whole time
    assert db.execute("SELECT COUNT(*) FROM traffic_5min").fetchone()[0] > 90
    assert totals(db)[0] == 99000


def test_counter_stepping_back_is_ignored(db, now):
    record(db, [torrent("a", 1000)], now)
    record(db, [torrent("a", 900)], now + 60)
    record(db, [torrent("a", 950)], now + 120)
    assert totals(db)[0] == 50


def test_deleted_and_added_back_keeps_the_old_total(db, now):
    record(db, [torrent("x", 1000), torrent("y", 50)], now)
    record(db, [torrent("x", 1500, active=60), torrent("y", 50)], now + 60)
    record(db, [torrent("y", 50)], now + 600)
    record(db, [torrent("x", 10, active=30, added=now + 5000)], now + 5060)
    got = {t["hash"]: t for t in history(db, "6h", now + 5061)["torrents"]}
    assert (got["x"]["earlier"], got["x"]["allUp"], sum(got["x"]["up"])) == (1500, 10, 510)
    assert got["y"]["removed"] and got["y"]["allUp"] == 50


def test_older_databases_are_upgraded(tmp_path, now):
    db = connect(tmp_path / "old.db")
    set_up(db)
    record(db, [torrent("a", 5)], now)
    for column in ("completed_on", "seeding_time", "earlier_up"):
        db.execute(f"ALTER TABLE torrents DROP COLUMN {column}")
    set_up(db)
    set_up(db)
    record(db, [torrent("a", 9, completion_on=77, seeding_time=8)], now + 60)
    row = db.execute("SELECT uploaded, completed_on, seeding_time FROM torrents").fetchone()
    assert tuple(row) == (9, 77, 8)
    db.close()


def test_login_when_needed():
    with FakeQbt([torrent("a")], password="p%26w") as fake:
        client = QBittorrent(fake.url, "admin", "p&w")
        assert client.torrents()[0]["hash"] == "a"
        assert client.torrents() and fake.logins == 1
        with pytest.raises(PermissionError, match="rejected"):
            QBittorrent(fake.url, "admin", "wrong").torrents()
        with pytest.raises(PermissionError, match="Bypass"):
            QBittorrent(fake.url).torrents()
