import datetime as dt
import shutil

import pytest
from fake import torrent

from qbthistory import backup
from qbthistory.settings import settings
from qbthistory.storage import connect, record


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Drive").mkdir()
    return tmp_path / "Drive" / "Backups"


@pytest.fixture
def full(db_path, now):
    db = connect(db_path)
    for i in range(200):
        record(db, [torrent("a", i * 1000, active=i * 1800)], now + i * 1800)
    db.close()
    return db_path


def run(path, sql):
    db = connect(path)
    with db:
        db.execute(sql)
    db.close()


def problem(path):
    return settings(path).get("backup_problem")


def test_missing_parent_folder_is_an_error(full, tmp_path):
    with pytest.raises(RuntimeError, match="isn't there"):
        backup.make_backup(full, tmp_path / "gone" / "Backups")


def test_one_a_day_and_readable(full, folder, tmp_path):
    first = backup.make_backup(full, folder)
    assert backup.make_backup(full, folder) == first
    backup.unpack_backup(first, tmp_path / "copy.db")
    assert backup.missing_from(tmp_path / "copy.db", full) == []
    assert not list(full.parent.glob("*.tmp")) and not list(folder.glob("*.partial"))


def test_keeps_the_newest_and_one_a_month_and_nothing_else_is_touched(full, folder):
    one = backup.make_backup(full, folder)
    (folder / "my notes.txt").write_text("mine")
    days = [dt.date.today() - dt.timedelta(days=i) for i in range(1, 400)]
    for d in days:
        shutil.copy(one, folder / f"qbt_history {d}.db.gz")
    backup.make_backup(full, folder)
    left = {f.name for f in folder.iterdir()}
    months = {str(d)[:7] for d in [dt.date.today(), *days]}
    assert "my notes.txt" in left
    assert {n[12:19] for n in left if n.startswith("qbt")} == months
    assert len(left) <= 1 + backup.KEEP_NEWEST + len(months)


def test_missing_history_stops_all_deleting_until_fixed(full, folder, now):
    good = backup.make_backup(full, folder)
    shutil.copy(full, full.parent / "full.db")
    run(full, f"DELETE FROM traffic_5min WHERE ts < {now + 86400}")
    for i in range(1, 60):
        shutil.copy(good, folder / f"qbt_history {dt.date.today() - dt.timedelta(days=i)}.db.gz")
    before = len(list(folder.iterdir()))
    backup.make_backup(full, folder)
    backup.make_backup(full, folder)  # still judged against the good one, not the last one
    assert problem(full)["good"] == good.name and "5-minute totals" in problem(full)["lost"][0]
    assert len(list(folder.iterdir())) == before + 2
    shutil.copy(full.parent / "full.db", full)
    backup.make_backup(full, folder)
    assert problem(full) is None


def test_removed_on_purpose_can_be_accepted(full, folder):
    backup.make_backup(full, folder)
    run(full, "DELETE FROM traffic_5min")
    backup.make_backup(full, folder)
    assert problem(full)
    accepted = backup.make_backup(full, folder, compare=False)
    assert problem(full) is None and backup.backups_in(folder)[0] == accepted
    backup.make_backup(full, folder)
    assert problem(full) is None


def test_missing_torrents_are_noticed(full, folder):
    backup.make_backup(full, folder)
    run(full, "DELETE FROM torrents")
    backup.make_backup(full, folder)
    assert "1 torrent" in problem(full)["lost"]


def test_an_unreadable_backup_is_reported(full, folder):
    folder.mkdir()
    (folder / "qbt_history 2020-01-01.db.gz").write_bytes(b"junk")
    backup.make_backup(full, folder)
    assert problem(full)["unreadable"] == ["qbt_history 2020-01-01.db.gz"]
