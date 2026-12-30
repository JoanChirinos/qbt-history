import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fake import FakeQbt, torrent  # noqa: E402

from qbthistory import storage  # noqa: E402

NOW = 1_790_000_000 // 3600 * 3600  # a fixed time at the start of an hour


@pytest.fixture
def now():
    return NOW


@pytest.fixture
def db_path(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    db = storage.connect(folder / "h.db")
    storage.set_up(db)
    db.close()
    return folder / "h.db"


@pytest.fixture
def db(db_path):
    db = storage.connect(db_path)
    yield db
    db.close()


@pytest.fixture
def qbt():
    with FakeQbt([torrent("a", 1000, name="One"), torrent("b", 2000, name="Two")]) as fake:
        yield fake
