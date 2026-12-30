"""Runs the real program: starting, stopping, restoring, and being killed."""
import json
import os
import random
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path

import pytest

from qbthistory import storage
from qbthistory.server import Server

ENTRY = Path(__file__).resolve().parent.parent / "qbt_history.py"


def free_port():
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def program(tmp_path, qbt):
    qbt.rate = 1000
    db, port = tmp_path / "data" / "h.db", free_port()

    def run(*flags):
        done = subprocess.run([sys.executable, str(ENTRY), "--url", qbt.url, "--port", str(port),
                               "--db", str(db), *flags], capture_output=True, text=True,
                              timeout=60)
        return done.returncode, done.stdout + done.stderr

    run.db, run.port = db, port
    yield run
    run("--stop")


def test_port_can_come_from_the_environment(tmp_path, qbt):
    port, db = free_port(), tmp_path / "h.db"

    def run(flag, value):
        return subprocess.run([sys.executable, str(ENTRY), "--url", qbt.url, "--db", str(db), flag],
                              env={**os.environ, "QBT_HISTORY_PORT": value}, capture_output=True,
                              text=True, timeout=60)

    try:
        assert f"http://127.0.0.1:{port}" in run("--restart", str(port)).stdout
        assert ask(port, "/")
    finally:
        assert "Stopped" in run("--stop", "").stdout
    assert "invalid int value" in run("--stop", "abc").stderr


def test_starting_never_looks_up_the_network_name(monkeypatch):
    def slow(*args):
        raise AssertionError("this can take half a minute on a Mac")
    monkeypatch.setattr(socket, "getfqdn", slow)
    Server(("127.0.0.1", 0), None).server_close()


def ask(port, path, data=None, **headers):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data, headers)
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read()


def uploaded(path):
    with closing(storage.connect(path)) as db:
        return db.execute("SELECT SUM(uploaded) FROM torrents").fetchone()[0]


def test_start_page_and_stop(program):
    assert "Running hidden" in program("--restart")[1]
    time.sleep(3)
    summary = json.loads(ask(program.port, "/api/summary"))
    assert summary["status"]["error"] is None and summary["allTime"] == [7000, 1000]
    for path in ("/", "/insights", "/static/app.js", "/static/common.js", "/static/insights.js",
                 "/static/style.css", "/api/view?last=live", "/api/view?last=24h", "/api/insights",
                 "/api/view?last=live&detail=2s", "/api/view?last=live&detail=5min",
                 f"/api/view?from={int(time.time()) - 60}&to={int(time.time())}"):
        assert ask(program.port, path), path
    for path in ("/static/../cli.py", "/api/view?last=x", "/api/view?from=9&to=1", "/api/view",
                 "/api/view?from=99999999999&to=99999999999999"):
        with pytest.raises(urllib.error.HTTPError):
            ask(program.port, path)
    saved = uploaded(program.db)
    assert "everything is saved" in program("--stop")[1]
    assert uploaded(program.db) > saved  # the last readings were kept
    assert "No running copy" in program("--stop")[1]


def test_only_local_names_and_only_our_own_stop(program):
    program("--restart")
    with pytest.raises(urllib.error.HTTPError) as e:
        ask(program.port, "/api/summary", Host="evil.example")
    assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as e:
        ask(program.port, "/api/stop", b"", **{"X-Token": "guess"})
    assert e.value.code == 403
    assert ask(program.port, "/api/summary")


def test_backup_and_restore(program, tmp_path):
    (tmp_path / "Drive").mkdir()
    assert program("--backup")[0] == 1
    program("--restart")
    time.sleep(1)
    assert program("--backup-to", str(tmp_path / "Drive" / "B"), "--backup")[0] == 0
    with closing(storage.connect(program.db)) as db, db:
        db.execute("UPDATE torrents SET name = 'WRECKED'")
    code, said = program("--restore")
    assert code == 0 and "set aside" in said and "Running hidden" in said
    with closing(storage.connect(program.db)) as db:
        assert not db.execute("SELECT 1 FROM torrents WHERE name = 'WRECKED'").fetchone()
    assert len(list(program.db.parent.glob("*before restore*.db"))) == 1
    (tmp_path / "bad.gz").write_bytes(b"junk")
    code, said = program("--restore", str(tmp_path / "bad.gz"))
    assert code == 1 and "Nothing was changed" in said
    assert ask(program.port, "/api/summary")


WRITER = """
import sys, time
sys.path[:0] = [{repo!r}, {tests!r}]
from fake import torrent
from qbthistory import live, storage
db = storage.connect({path!r})
last = db.execute("SELECT MAX(stop) FROM watched").fetchone()[0] or {start}
row = db.execute("SELECT uploaded FROM torrents WHERE hash = 'a'").fetchone()
up, now, i, run = row[0] if row else 0, last + .01, 0, live.Live()
if row:
    run.load(db, now)
while True:
    x = [torrent(h, up * k, active=int(now - {start})) for h, k in (("a", 1), ("b", 2))]
    run.add(x, now)
    if i % 30 == 0:
        storage.record(db, x, int(now)); run.flush(db); run.after_save(db, now)
    i += 1; now += 2; up += 1000
"""


def test_killed_mid_write_the_totals_stay_exact(db_path, now):
    random.seed(5)
    code = WRITER.format(repo=str(ENTRY.parent), tests=str(Path(__file__).parent),
                         path=str(db_path), start=now)
    for _ in range(25):
        writer = subprocess.Popen([sys.executable, "-c", code])
        time.sleep(.3 + random.random() * .4)
        writer.kill()
        writer.wait()
        with closing(storage.connect(db_path)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            total, hourly, fine = (db.execute(q).fetchone()[0] or 0 for q in (
                "SELECT SUM(uploaded) FROM torrents", "SELECT SUM(up) FROM traffic_hourly",
                "SELECT SUM(up) FROM traffic_5min"))
            assert total == hourly == fine
    assert total > 0
